"""Postgres access: migrations and queries for documents, extractions, corrections and jobs."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from rapidfuzz import fuzz

from docextract.config import get_settings
from docextract.pipeline.fewshot import FewShotExample

Row = dict[str, Any]

MIGRATIONS: list[str] = [
    """
    CREATE TABLE documents (
        id BIGSERIAL PRIMARY KEY,
        filename TEXT NOT NULL,
        sha256 TEXT NOT NULL UNIQUE,
        content_type TEXT,
        storage_path TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'queued'
            CHECK (status IN ('queued','processing','auto_approved','needs_review',
                              'approved','failed')),
        doc_type TEXT,
        n_pages INT NOT NULL DEFAULT 1,
        error TEXT,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        processed_at TIMESTAMPTZ
    );
    CREATE INDEX documents_status_idx ON documents (status);

    CREATE TABLE extractions (
        id BIGSERIAL PRIMARY KEY,
        document_id BIGINT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
        version INT NOT NULL,
        data JSONB NOT NULL,
        confidence JSONB NOT NULL DEFAULT '{}',
        boxes JSONB NOT NULL DEFAULT '{}',
        issues JSONB NOT NULL DEFAULT '[]',
        trace JSONB NOT NULL DEFAULT '[]',
        text TEXT NOT NULL DEFAULT '',
        source TEXT NOT NULL CHECK (source IN ('machine','human')),
        tokens INT NOT NULL DEFAULT 0,
        cost_usd DOUBLE PRECISION NOT NULL DEFAULT 0,
        ms DOUBLE PRECISION NOT NULL DEFAULT 0,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        UNIQUE (document_id, version)
    );

    CREATE TABLE corrections (
        id BIGSERIAL PRIMARY KEY,
        document_id BIGINT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
        field TEXT NOT NULL,
        old_value TEXT,
        new_value TEXT,
        vendor_name TEXT,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    );
    CREATE INDEX corrections_vendor_idx ON corrections (lower(vendor_name));

    CREATE TABLE jobs (
        id BIGSERIAL PRIMARY KEY,
        document_id BIGINT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
        status TEXT NOT NULL DEFAULT 'queued'
            CHECK (status IN ('queued','running','done','failed')),
        attempts INT NOT NULL DEFAULT 0,
        max_attempts INT NOT NULL DEFAULT 3,
        run_after TIMESTAMPTZ NOT NULL DEFAULT now(),
        locked_at TIMESTAMPTZ,
        error TEXT,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        failed_at TIMESTAMPTZ
    );
    CREATE INDEX jobs_claim_idx ON jobs (status, run_after);
    """,
]


def connect(url: str | None = None) -> psycopg.Connection[Row]:
    return psycopg.connect(
        url or get_settings().database_url, row_factory=dict_row, autocommit=True
    )


@contextmanager
def conn_ctx(url: str | None = None) -> Iterator[psycopg.Connection[Row]]:
    conn = connect(url)
    try:
        yield conn
    finally:
        conn.close()


def migrate(conn: psycopg.Connection[Row]) -> None:
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(727001)")
        conn.execute("CREATE TABLE IF NOT EXISTS schema_version (version INT NOT NULL)")
        row = conn.execute("SELECT max(version) AS v FROM schema_version").fetchone()
        current = (row or {}).get("v") or 0
        for i, sql in enumerate(MIGRATIONS, start=1):
            if i > current:
                conn.execute(sql.encode())
                conn.execute("INSERT INTO schema_version (version) VALUES (%s)", (i,))


# --- documents -----------------------------------------------------------------------------


def create_document(
    conn: psycopg.Connection[Row],
    *,
    filename: str,
    sha256: str,
    content_type: str | None,
    storage_path: str,
) -> tuple[Row, bool]:
    """Insert a document and its job. Returns (row, duplicate). Dedupes by sha256."""
    with conn.transaction():
        row = conn.execute(
            """INSERT INTO documents (filename, sha256, content_type, storage_path)
               VALUES (%s,%s,%s,%s) ON CONFLICT (sha256) DO NOTHING RETURNING *""",
            (filename, sha256, content_type, storage_path),
        ).fetchone()
        if row is None:
            existing = conn.execute("SELECT * FROM documents WHERE sha256=%s", (sha256,)).fetchone()
            assert existing is not None
            return existing, True
        conn.execute("INSERT INTO jobs (document_id) VALUES (%s)", (row["id"],))
        return row, False


def get_document(conn: psycopg.Connection[Row], doc_id: int) -> Row | None:
    return conn.execute("SELECT * FROM documents WHERE id=%s", (doc_id,)).fetchone()


def set_status(
    conn: psycopg.Connection[Row],
    doc_id: int,
    status: str,
    *,
    doc_type: str | None = None,
    error: str | None = None,
    n_pages: int | None = None,
    processed: bool = False,
) -> None:
    conn.execute(
        """UPDATE documents SET status=%s,
             doc_type=COALESCE(%s, doc_type), error=%s, n_pages=COALESCE(%s, n_pages),
             processed_at=CASE WHEN %s THEN now() ELSE processed_at END
           WHERE id=%s""",
        (status, doc_type, error, n_pages, processed, doc_id),
    )


_LIST_SELECT = """
SELECT d.id, d.filename, d.status, d.doc_type, d.created_at, d.processed_at,
       e.data->>'vendor_name' AS vendor_name,
       e.data->>'invoice_number' AS invoice_number,
       e.data->>'issue_date' AS issue_date,
       e.data->>'total' AS total,
       e.data->>'currency' AS currency,
       (SELECT min(value::float) FROM jsonb_each_text(e.confidence)
        WHERE position('line_items.' in key) <> 1 AND key <> 'doc_type'
       ) AS min_confidence
FROM documents d
LEFT JOIN LATERAL (
    SELECT * FROM extractions x WHERE x.document_id = d.id ORDER BY version DESC LIMIT 1
) e ON true
"""


def list_documents(
    conn: psycopg.Connection[Row],
    *,
    status: str | None = None,
    q: str | None = None,
    page: int = 1,
    page_size: int = 50,
) -> tuple[list[Row], int]:
    where, params = [], []
    if status:
        where.append("d.status = %s")
        params.append(status)
    if q:
        where.append(
            "(d.filename ILIKE %s OR e.data->>'vendor_name' ILIKE %s "
            "OR e.data->>'invoice_number' ILIKE %s)"
        )
        params += [f"%{q}%"] * 3
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    total_row = conn.execute(
        f"SELECT count(*) AS n FROM ({_LIST_SELECT}{clause}) t",
        params,
    ).fetchone()
    total = int(total_row["n"]) if total_row else 0
    # needs_review: worst confidence first so reviewers hit the risky ones; else newest first
    order = "min_confidence ASC NULLS LAST, id DESC" if status == "needs_review" else "d.id DESC"
    rows = conn.execute(
        f"{_LIST_SELECT}{clause} ORDER BY {order} LIMIT %s OFFSET %s",
        [*params, page_size, (max(page, 1) - 1) * page_size],
    ).fetchall()
    return rows, total


def status_counts(conn: psycopg.Connection[Row]) -> dict[str, int]:
    rows = conn.execute("SELECT status, count(*) AS n FROM documents GROUP BY status").fetchall()
    return {r["status"]: int(r["n"]) for r in rows}


def stats(conn: psycopg.Connection[Row]) -> dict[str, Any]:
    counts = status_counts(conn)
    total = sum(counts.values())
    auto = counts.get("auto_approved", 0)
    # auto-approve rate among documents the machine has decided on
    decided = auto + counts.get("needs_review", 0) + counts.get("approved", 0)
    today = conn.execute(
        "SELECT count(*) AS n FROM documents WHERE created_at >= date_trunc('day', now())"
    ).fetchone()
    agg = conn.execute(
        """SELECT avg(cost_usd) AS c, avg(ms) AS m FROM extractions
           WHERE source='machine' AND version = (
               SELECT min(version) FROM extractions y
               WHERE y.document_id = extractions.document_id AND y.source='machine')"""
    ).fetchone()
    return {
        "counts": counts,
        "total": total,
        "auto_approve_rate": (auto / decided) if decided else None,
        "docs_today": int(today["n"]) if today else 0,
        "avg_cost_usd": float(agg["c"]) if agg and agg["c"] is not None else None,
        "avg_ms": float(agg["m"]) if agg and agg["m"] is not None else None,
    }


# --- extractions ---------------------------------------------------------------------------


def add_extraction(
    conn: psycopg.Connection[Row],
    doc_id: int,
    *,
    data: dict[str, Any],
    confidence: dict[str, float],
    boxes: dict[str, Any],
    issues: list[Any],
    trace: list[Any],
    source: str,
    text: str = "",
    tokens: int = 0,
    cost_usd: float = 0.0,
    ms: float = 0.0,
) -> int:
    with conn.transaction():
        conn.execute("SELECT id FROM documents WHERE id=%s FOR UPDATE", (doc_id,))
        row = conn.execute(
            "SELECT COALESCE(max(version), 0) + 1 AS v FROM extractions WHERE document_id=%s",
            (doc_id,),
        ).fetchone()
        assert row is not None
        version = int(row["v"])
        conn.execute(
            """INSERT INTO extractions
               (document_id, version, data, confidence, boxes, issues, trace, text, source,
                tokens, cost_usd, ms)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (
                doc_id,
                version,
                Jsonb(data),
                Jsonb(confidence),
                Jsonb(boxes),
                Jsonb(issues),
                Jsonb(trace),
                text,
                source,
                tokens,
                cost_usd,
                ms,
            ),
        )
    return version


def latest_extraction(conn: psycopg.Connection[Row], doc_id: int) -> Row | None:
    return conn.execute(
        "SELECT * FROM extractions WHERE document_id=%s ORDER BY version DESC LIMIT 1", (doc_id,)
    ).fetchone()


def extraction_history(conn: psycopg.Connection[Row], doc_id: int) -> list[Row]:
    return conn.execute(
        """SELECT version, source, created_at FROM extractions
           WHERE document_id=%s ORDER BY version""",
        (doc_id,),
    ).fetchall()


def export_rows(conn: psycopg.Connection[Row]) -> list[Row]:
    return conn.execute(
        f"""SELECT x.*, e2.data AS data FROM ({_LIST_SELECT}) x
            JOIN LATERAL (SELECT data FROM extractions WHERE document_id = x.id
                          ORDER BY version DESC LIMIT 1) e2 ON true
            WHERE x.status IN ('approved','auto_approved') ORDER BY x.id"""
    ).fetchall()


# --- corrections and few-shot store ----------------------------------------------------------


def add_corrections(
    conn: psycopg.Connection[Row],
    doc_id: int,
    vendor_name: str | None,
    changes: list[tuple[str, Any, Any]],
) -> None:
    with conn.cursor() as cur:
        for field, old, new in changes:
            cur.execute(
                """INSERT INTO corrections (document_id, field, old_value, new_value, vendor_name)
                   VALUES (%s,%s,%s,%s,%s)""",
                (
                    doc_id,
                    field,
                    None if old is None else _as_text(old),
                    None if new is None else _as_text(new),
                    vendor_name,
                ),
            )


def _as_text(v: Any) -> str:
    return v if isinstance(v, str) else json.dumps(v, sort_keys=True)


class PgFewShotStore:
    """FewShotStore backed by the corrections table.

    Examples are documents a human corrected, for the vendor the new document appears to come
    from (vendor name found in the head of the text), newest first.
    """

    def __init__(self, url: str | None = None) -> None:
        self.url = url

    def examples_for(self, text: str, limit: int = 3) -> list[FewShotExample]:
        head = " ".join(text[:800].casefold().split())  # layout text pads words with spaces
        with conn_ctx(self.url) as conn:
            rows = conn.execute(
                """SELECT DISTINCT ON (e.document_id) e.document_id, e.text, e.data, e.created_at
                   FROM extractions e
                   WHERE e.source = 'human'
                     AND EXISTS (SELECT 1 FROM corrections c WHERE c.document_id = e.document_id)
                   ORDER BY e.document_id, e.version DESC"""
            ).fetchall()
        rows.sort(key=lambda r: r["created_at"], reverse=True)
        out: list[FewShotExample] = []
        for r in rows:
            name = str(r["data"].get("vendor_name") or "").strip()
            if not name:
                continue
            low = name.casefold()
            if low in head or fuzz.partial_ratio(low, head) >= 92:
                fields = {
                    k: (None if v is None else str(v))
                    for k, v in r["data"].items()
                    if k != "line_items"
                }
                out.append(FewShotExample(vendor_name=name, text=r["text"][:4000], fields=fields))
            if len(out) >= limit:
                break
        return out


# --- jobs ----------------------------------------------------------------------------------

STALE_AFTER_SECONDS = 900


def enqueue_job(conn: psycopg.Connection[Row], doc_id: int) -> None:
    conn.execute("INSERT INTO jobs (document_id) VALUES (%s)", (doc_id,))


def claim_job(conn: psycopg.Connection[Row]) -> Row | None:
    """Atomically claim the next runnable job (FOR UPDATE SKIP LOCKED)."""
    with conn.transaction():
        # recover jobs whose worker died mid-flight
        conn.execute(
            """UPDATE jobs SET status='queued', locked_at=NULL
               WHERE status='running' AND locked_at < now() - make_interval(secs => %s)""",
            (STALE_AFTER_SECONDS,),
        )
        return conn.execute(
            """UPDATE jobs SET status='running', attempts=attempts+1, locked_at=now()
               WHERE id = (SELECT id FROM jobs WHERE status='queued' AND run_after <= now()
                           ORDER BY id FOR UPDATE SKIP LOCKED LIMIT 1)
               RETURNING *"""
        ).fetchone()


def complete_job(conn: psycopg.Connection[Row], job_id: int) -> None:
    conn.execute("UPDATE jobs SET status='done', locked_at=NULL, error=NULL WHERE id=%s", (job_id,))


def fail_job(
    conn: psycopg.Connection[Row], job: Row, error: str, backoff_seconds: float = 2.0
) -> bool:
    """Record a failure. Returns True if the job will be retried, False if it is dead."""
    if job["attempts"] >= job["max_attempts"]:
        conn.execute(
            "UPDATE jobs SET status='failed', failed_at=now(), locked_at=NULL, "
            "error=%s WHERE id=%s",
            (error, job["id"]),
        )
        return False
    conn.execute(
        """UPDATE jobs SET status='queued', locked_at=NULL, error=%s,
             run_after = now() + make_interval(secs => %s) WHERE id=%s""",
        (error, backoff_seconds * job["attempts"], job["id"]),
    )
    return True


def reset_database_for_tests(conn: psycopg.Connection[Row]) -> None:
    """Truncate all data. Refuses to run unless the connected database name ends in _test."""
    name_row = conn.execute("SELECT current_database() AS n").fetchone()
    name = name_row["n"] if name_row else ""
    if not name.endswith("_test"):
        raise RuntimeError(f"refusing to reset database {name!r}: name must end in _test")
    conn.execute("TRUNCATE jobs, corrections, extractions, documents RESTART IDENTITY CASCADE")
