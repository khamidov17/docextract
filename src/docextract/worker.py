"""Queue worker: claims jobs from Postgres (FOR UPDATE SKIP LOCKED) and runs the pipeline."""

from __future__ import annotations

import logging
import signal
import threading
import time
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import Any

import psycopg

from docextract import db
from docextract.config import get_settings
from docextract.schema import ExtractionResult

log = logging.getLogger("docextract.worker")

ProcessFn = Callable[[Path, Any], ExtractionResult]


def default_process(path: Path, few_shot_store: Any) -> ExtractionResult:
    from docextract.pipeline import process_file

    return process_file(path, get_settings(), few_shot_store=few_shot_store)


def store_result(conn: psycopg.Connection[db.Row], doc_id: int, res: ExtractionResult) -> None:
    db.add_extraction(
        conn,
        doc_id,
        data=res.document.model_dump(mode="json"),
        confidence=res.confidence,
        boxes={k: [b.model_dump(mode="json") for b in v] for k, v in res.boxes.items()},
        issues=[i.model_dump(mode="json") for i in res.issues],
        trace=[t.model_dump(mode="json") for t in res.trace],
        source="machine",
        text=res.text,
        tokens=res.tokens,
        cost_usd=res.cost_usd,
        ms=res.ms,
    )
    db.set_status(
        conn,
        doc_id,
        res.status,
        doc_type=res.doc_type,
        n_pages=res.n_pages,
        processed=True,
    )


def run_job(
    conn: psycopg.Connection[db.Row],
    job: db.Row,
    process: ProcessFn = default_process,
    few_shot_store: Any = None,
    backoff_seconds: float = 2.0,
) -> bool:
    """Run one claimed job. Returns True on success. Failures are retried up to max_attempts."""
    doc = db.get_document(conn, job["document_id"])
    if doc is None:
        db.complete_job(conn, job["id"])
        return False
    db.set_status(conn, doc["id"], "processing")
    try:
        res = process(Path(doc["storage_path"]), few_shot_store)
        store_result(conn, doc["id"], res)
    except Exception as exc:
        msg = f"{type(exc).__name__}: {exc}"
        log.warning("job %s failed (attempt %s): %s", job["id"], job["attempts"], msg)
        log.debug("".join(traceback.format_exception(exc)))
        will_retry = db.fail_job(conn, job, msg, backoff_seconds)
        db.set_status(conn, doc["id"], "queued" if will_retry else "failed", error=msg)
        return False
    db.complete_job(conn, job["id"])
    return True


def work_once(
    conn: psycopg.Connection[db.Row],
    process: ProcessFn = default_process,
    few_shot_store: Any = None,
    backoff_seconds: float = 2.0,
) -> bool:
    """Claim and run a single job. Returns False if the queue was empty."""
    job = db.claim_job(conn)
    if job is None:
        return False
    run_job(conn, job, process, few_shot_store, backoff_seconds)
    return True


def _loop(
    url: str | None,
    stop: threading.Event,
    process: ProcessFn,
    poll_seconds: float,
) -> None:
    store = db.PgFewShotStore(url)
    conn = db.connect(url)
    try:
        while not stop.is_set():
            try:
                busy = work_once(conn, process, store)
            except psycopg.OperationalError:
                log.exception("database connection lost; reconnecting")
                time.sleep(2)
                conn = db.connect(url)
                continue
            if not busy:
                stop.wait(poll_seconds)
    finally:
        conn.close()


def run(
    url: str | None = None,
    concurrency: int | None = None,
    process: ProcessFn = default_process,
    poll_seconds: float = 1.0,
    stop: threading.Event | None = None,
) -> None:
    settings = get_settings()
    n = concurrency or settings.worker_concurrency
    stop = stop or threading.Event()
    with db.conn_ctx(url) as conn:
        db.migrate(conn)
    threads = [
        threading.Thread(target=_loop, args=(url, stop, process, poll_seconds), daemon=True)
        for _ in range(n)
    ]
    for t in threads:
        t.start()
    log.info("worker started with concurrency %s", n)
    try:
        while not stop.is_set() and any(t.is_alive() for t in threads):
            time.sleep(0.5)
    finally:
        stop.set()
        for t in threads:
            t.join(timeout=5)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    run(stop=stop)


if __name__ == "__main__":
    main()
