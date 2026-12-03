"""Worker + API + real pipeline with a fake chat model: the corrections loop end to end."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from dbfixtures import db_url  # noqa: F401
from fastapi.testclient import TestClient
from test_pipeline import good_raw

from docextract import api, db, worker
from docextract.config import Settings
from docextract.llm import FakeChatModel
from docextract.pipeline import process_file

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "data" / "docs"


def vendor_pair() -> tuple[Path, Path]:
    by: dict[str, list[Path]] = {}
    for f in sorted((ROOT / "data" / "labels").glob("*.json")):
        lab = json.loads(f.read_text())
        if not lab["_meta"]["scanned"] and lab["_meta"]["file"].endswith(".pdf"):
            by.setdefault(lab["vendor_name"], []).append(DOCS / lab["_meta"]["file"])
    for files in by.values():
        if len(files) >= 2:
            return files[0], files[1]
    raise AssertionError("no vendor with two digital pdfs")


@pytest.fixture
def client(db_url, tmp_path):  # noqa: F811
    with TestClient(api.create_app(database_url=db_url, storage_dir=str(tmp_path))) as c:
        c.db_url = db_url  # type: ignore[attr-defined]
        yield c


def test_correction_becomes_few_shot_for_next_document_of_same_vendor(client):
    first, second = vendor_pair()
    models: dict[str, FakeChatModel] = {}

    def process(path, store):
        original = next(f for f in (first, second) if f.read_bytes() == path.read_bytes())
        model = FakeChatModel(responses=[good_raw(original)])
        models[original.name] = model
        return process_file(path, Settings(llm_provider="fake"), few_shot_store=store, model=model)

    ids = []
    for f in (first, second):
        r = client.post(
            "/api/documents", files=[("files", (f.name, f.read_bytes(), "application/pdf"))]
        )
        ids.append(r.json()[0]["id"])

    with db.conn_ctx(client.db_url) as conn:
        store = db.PgFewShotStore(client.db_url)
        job = db.claim_job(conn)
        assert job is not None and job["document_id"] == ids[0]
        worker.run_job(conn, job, process, store)

        d = client.get(f"/api/documents/{ids[0]}").json()
        assert d["extraction"]["boxes"]["total"], "boxes come through from the pipeline"
        assert d["status"] in ("auto_approved", "needs_review")
        assert (
            client.patch(
                f"/api/documents/{ids[0]}", json={"fields": {"tax": "7777.77"}}
            ).status_code
            == 200
        )

        job = db.claim_job(conn)
        assert job is not None
        worker.run_job(conn, job, process, store)

    prompt = "\n".join(str(m.content) for call in models[second.name].calls for m in call)
    assert "7777.77" in prompt
    assert not any("7777.77" in str(m.content) for call in models[first.name].calls for m in call)
