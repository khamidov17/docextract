"""FastAPI service: upload, list, review, correct, approve, export."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import psycopg
from fastapi import Depends, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, ValidationError

from docextract import db
from docextract.config import ROOT, get_settings
from docextract.pipeline.validate import validate_document
from docextract.schema import Document, Issue

from .render import render_page_png

ALLOWED_EXT = {".pdf", ".png", ".jpg", ".jpeg"}
CONTENT_TYPES = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
}
EDITABLE_FIELDS = [
    "doc_type",
    "vendor_name",
    "vendor_tax_id",
    "invoice_number",
    "issue_date",
    "due_date",
    "currency",
    "bill_to_name",
    "subtotal",
    "tax",
    "total",
    "shipping",
    "discount",
]
MAX_UPLOAD_BYTES = 25 * 1024 * 1024


class PatchBody(BaseModel):
    fields: dict[str, Any] = {}
    line_items: list[dict[str, Any]] | None = None


def revalidate(doc: Document) -> list[Issue]:
    """Run the pipeline's pure-code validation on a (human edited) document."""
    return validate_document(doc)


def _norm(v: Any) -> Any:
    if v == "":
        return None
    return v


def _diff_data(old: dict[str, Any], new: dict[str, Any]) -> list[tuple[str, Any, Any]]:
    changes: list[tuple[str, Any, Any]] = []
    for key in EDITABLE_FIELDS:
        if old.get(key) != new.get(key):
            changes.append((key, old.get(key), new.get(key)))
    old_items, new_items = old.get("line_items") or [], new.get("line_items") or []
    for i in range(max(len(old_items), len(new_items))):
        if i >= len(new_items):
            changes.append((f"line_items.{i}", old_items[i], None))
        elif i >= len(old_items):
            changes.append((f"line_items.{i}", None, new_items[i]))
        else:
            for col in ("description", "quantity", "unit_price", "amount"):
                if old_items[i].get(col) != new_items[i].get(col):
                    changes.append(
                        (f"line_items.{i}.{col}", old_items[i].get(col), new_items[i].get(col))
                    )
    return changes


def _extraction_out(row: db.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {
        "version": row["version"],
        "data": row["data"],
        "confidence": row["confidence"],
        "boxes": row["boxes"],
        "issues": row["issues"],
        "source": row["source"],
        "tokens": row["tokens"],
        "cost_usd": row["cost_usd"],
        "ms": row["ms"],
        "created_at": row["created_at"].isoformat(),
    }


def detail(conn: psycopg.Connection[db.Row], doc_id: int) -> dict[str, Any]:
    doc = db.get_document(conn, doc_id)
    if doc is None:
        raise HTTPException(404, "document not found")
    ext = db.latest_extraction(conn, doc_id)
    machine = conn.execute(
        "SELECT trace FROM extractions WHERE document_id=%s AND source='machine' "
        "ORDER BY version DESC LIMIT 1",
        (doc_id,),
    ).fetchone()
    return {
        "id": doc["id"],
        "filename": doc["filename"],
        "status": doc["status"],
        "doc_type": doc["doc_type"],
        "created_at": doc["created_at"].isoformat(),
        "processed_at": doc["processed_at"].isoformat() if doc["processed_at"] else None,
        "pages": doc["n_pages"],
        "error": doc["error"],
        "extraction": _extraction_out(ext),
        "trace": machine["trace"] if machine else [],
        "history": [
            {
                "version": h["version"],
                "source": h["source"],
                "created_at": h["created_at"].isoformat(),
            }
            for h in db.extraction_history(conn, doc_id)
        ],
    }


def _find_static() -> Path | None:
    for cand in (os.environ.get("WEB_DIST"), ROOT / "web" / "dist", Path("/app/web/dist")):
        if cand and (Path(cand) / "index.html").is_file():
            return Path(cand)
    return None


def create_app(database_url: str | None = None, storage_dir: str | None = None) -> FastAPI:
    settings = get_settings()
    url = database_url or settings.database_url
    storage = Path(storage_dir or settings.storage_dir)
    files_dir = storage / "files"
    pages_dir = storage / "pages"

    app = FastAPI(title="DocExtract", version="0.1.0")

    @app.on_event("startup")
    def _startup() -> None:
        files_dir.mkdir(parents=True, exist_ok=True)
        pages_dir.mkdir(parents=True, exist_ok=True)
        with db.conn_ctx(url) as conn:
            db.migrate(conn)

    def get_conn() -> Iterator[psycopg.Connection[db.Row]]:
        conn = db.connect(url)
        try:
            yield conn
        finally:
            conn.close()

    Conn = Depends(get_conn)

    @app.get("/healthz")
    def healthz(conn: psycopg.Connection[db.Row] = Conn) -> dict[str, str]:
        conn.execute("SELECT 1")
        return {"status": "ok"}

    @app.post("/api/documents")
    async def upload(
        files: list[UploadFile] = File(...), conn: psycopg.Connection[db.Row] = Conn
    ) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for f in files:
            name = Path(f.filename or "upload").name
            ext = Path(name).suffix.lower()
            if ext not in ALLOWED_EXT:
                raise HTTPException(415, f"unsupported file type: {name}")
            data = await f.read()
            if not data:
                raise HTTPException(400, f"empty file: {name}")
            if len(data) > MAX_UPLOAD_BYTES:
                raise HTTPException(413, f"file too large: {name}")
            sha = hashlib.sha256(data).hexdigest()
            path = files_dir / f"{sha}{ext}"
            files_dir.mkdir(parents=True, exist_ok=True)
            if not path.exists():
                tmp = path.with_suffix(path.suffix + ".part")
                tmp.write_bytes(data)
                tmp.replace(path)
            row, dup = db.create_document(
                conn,
                filename=name,
                sha256=sha,
                content_type=CONTENT_TYPES[ext],
                storage_path=str(path),
            )
            out.append(
                {
                    "id": row["id"],
                    "status": row["status"],
                    "filename": row["filename"],
                    "duplicate": dup,
                }
            )
        return out

    @app.get("/api/documents")
    def list_docs(
        status: str | None = None,
        q: str | None = None,
        page: int = 1,
        page_size: int = 50,
        conn: psycopg.Connection[db.Row] = Conn,
    ) -> dict[str, Any]:
        page_size = max(1, min(page_size, 200))
        rows, total = db.list_documents(conn, status=status, q=q, page=page, page_size=page_size)
        counts = db.status_counts(conn)
        counts["all"] = sum(counts.values())
        items = [
            {
                **r,
                "created_at": r["created_at"].isoformat(),
                "processed_at": r["processed_at"].isoformat() if r["processed_at"] else None,
            }
            for r in rows
        ]
        return {
            "items": items,
            "total": total,
            "page": page,
            "page_size": page_size,
            "counts": counts,
        }

    @app.get("/api/documents/{doc_id}")
    def get_doc(doc_id: int, conn: psycopg.Connection[db.Row] = Conn) -> dict[str, Any]:
        return detail(conn, doc_id)

    @app.get("/api/documents/{doc_id}/pages/{n}.png")
    def page_png(doc_id: int, n: int, conn: psycopg.Connection[db.Row] = Conn) -> Response:
        doc = db.get_document(conn, doc_id)
        if doc is None:
            raise HTTPException(404, "document not found")
        cache = pages_dir / doc["sha256"] / f"{n}.png"
        if not cache.exists():
            src = Path(doc["storage_path"])
            if not src.exists():
                raise HTTPException(404, "file missing from storage")
            png = render_page_png(src, n)
            if png is None:
                raise HTTPException(404, "page not found")
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_bytes(png)
        return FileResponse(
            cache, media_type="image/png", headers={"Cache-Control": "max-age=3600"}
        )

    @app.patch("/api/documents/{doc_id}")
    def patch_doc(
        doc_id: int, body: PatchBody, conn: psycopg.Connection[db.Row] = Conn
    ) -> dict[str, Any]:
        doc = db.get_document(conn, doc_id)
        if doc is None:
            raise HTTPException(404, "document not found")
        current = db.latest_extraction(conn, doc_id)
        if current is None:
            raise HTTPException(409, "document has no extraction yet")
        unknown = [k for k in body.fields if k not in EDITABLE_FIELDS]
        if unknown:
            raise HTTPException(422, f"unknown fields: {', '.join(unknown)}")
        merged = json.loads(json.dumps(current["data"]))
        for k, v in body.fields.items():
            merged[k] = _norm(v)
        if body.line_items is not None:
            merged["line_items"] = body.line_items
        try:
            new_doc = Document.model_validate(merged)
        except ValidationError as exc:
            msgs = "; ".join(
                f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()
            )
            raise HTTPException(422, msgs) from exc
        new_data = new_doc.model_dump(mode="json")
        changes = _diff_data(current["data"], new_data)
        if not changes:
            return detail(conn, doc_id)

        confidence = dict(current["confidence"])
        for field, _old, _new in changes:
            confidence[field] = 1.0
        # line items that were re-indexed or removed no longer have trustworthy confidences
        n_items = len(new_data["line_items"])
        confidence = {
            k: v
            for k, v in confidence.items()
            if not (k.startswith("line_items.") and int(k.split(".")[1]) >= n_items)
        }
        issues = [i.model_dump(mode="json") for i in revalidate(new_doc)]
        # A human edit is trusted, but not when the arithmetic still disagrees with it.
        for issue in issues:
            for field in issue.get("fields") or []:
                if field in confidence:
                    confidence[field] = min(confidence[field], 0.5)
        db.add_extraction(
            conn,
            doc_id,
            data=new_data,
            confidence=confidence,
            boxes=current["boxes"],
            issues=issues,
            trace=current["trace"],
            source="human",
            text=current["text"],
        )
        db.add_corrections(conn, doc_id, new_data.get("vendor_name") or None, changes)
        return detail(conn, doc_id)

    @app.post("/api/documents/{doc_id}/approve")
    def approve(doc_id: int, conn: psycopg.Connection[db.Row] = Conn) -> dict[str, Any]:
        doc = db.get_document(conn, doc_id)
        if doc is None:
            raise HTTPException(404, "document not found")
        if db.latest_extraction(conn, doc_id) is None:
            raise HTTPException(409, "document has no extraction yet")
        db.set_status(conn, doc_id, "approved", processed=False)
        return detail(conn, doc_id)

    @app.post("/api/documents/{doc_id}/reprocess")
    def reprocess(doc_id: int, conn: psycopg.Connection[db.Row] = Conn) -> dict[str, Any]:
        doc = db.get_document(conn, doc_id)
        if doc is None:
            raise HTTPException(404, "document not found")
        active = conn.execute(
            "SELECT 1 FROM jobs WHERE document_id=%s AND status IN ('queued','running')", (doc_id,)
        ).fetchone()
        if not active:
            db.enqueue_job(conn, doc_id)
        db.set_status(conn, doc_id, "queued")
        return {"id": doc_id, "status": "queued"}

    @app.get("/api/export.json")
    def export_json(conn: psycopg.Connection[db.Row] = Conn) -> JSONResponse:
        rows = db.export_rows(conn)
        return JSONResponse(
            [
                {"id": r["id"], "filename": r["filename"], "status": r["status"], **r["data"]}
                for r in rows
            ]
        )

    @app.get("/api/export.csv")
    def export_csv(conn: psycopg.Connection[db.Row] = Conn) -> Response:
        rows = db.export_rows(conn)
        cols = ["id", "filename", "status", *EDITABLE_FIELDS, "line_items"]
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(cols)
        for r in rows:
            d = r["data"]
            w.writerow(
                [r["id"], r["filename"], r["status"]]
                + [d.get(k) if d.get(k) is not None else "" for k in EDITABLE_FIELDS]
                + [json.dumps(d.get("line_items") or [])]
            )
        return Response(
            buf.getvalue(),
            media_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="docextract-export.csv"'},
        )

    @app.get("/api/stats")
    def get_stats(conn: psycopg.Connection[db.Row] = Conn) -> dict[str, Any]:
        return db.stats(conn)

    static = _find_static()
    if static is not None:
        index = static / "index.html"

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str, request: Request) -> Response:
            if path.startswith("api/"):
                raise HTTPException(404)
            candidate = (static / path).resolve()
            if path and candidate.is_file() and static.resolve() in candidate.parents:
                return FileResponse(candidate)
            return FileResponse(index)

    return app
