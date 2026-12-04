from __future__ import annotations

from decimal import Decimal

import pytest
from dbfixtures import db_url, fake_result, make_pdf  # noqa: F401
from fastapi.testclient import TestClient

from docextract import api, db, worker
from docextract.schema import Document


@pytest.fixture
def client(db_url, tmp_path):  # noqa: F811
    app = api.create_app(database_url=db_url, storage_dir=str(tmp_path))
    with TestClient(app) as c:
        c.db_url = db_url  # type: ignore[attr-defined]
        yield c


def upload(client, content: bytes | None = None, name="inv.pdf"):
    r = client.post(
        "/api/documents", files=[("files", (name, content or make_pdf(), "application/pdf"))]
    )
    assert r.status_code == 200, r.text
    return r.json()[0]


def process_all(client, **kw):
    with db.conn_ctx(client.db_url) as conn:
        while worker.work_once(conn, lambda p, s: fake_result(**kw)):
            pass


def test_healthz(client):
    assert client.get("/healthz").json() == {"status": "ok"}


def test_upload_dedupes_by_sha256(client):
    pdf = make_pdf("same")
    first = upload(client, pdf, "a.pdf")
    second = upload(client, pdf, "b.pdf")
    assert first["id"] == second["id"]
    assert first["duplicate"] is False and second["duplicate"] is True
    assert first["status"] == "queued"
    other = upload(client, make_pdf("different"))
    assert other["id"] != first["id"]
    with db.conn_ctx(client.db_url) as conn:
        assert conn.execute("SELECT count(*) AS n FROM jobs").fetchone()["n"] == 2


def test_upload_many_and_reject_bad_type(client):
    r = client.post(
        "/api/documents",
        files=[
            ("files", ("a.pdf", make_pdf("1"), "application/pdf")),
            ("files", ("b.pdf", make_pdf("2"), "application/pdf")),
        ],
    )
    assert len(r.json()) == 2
    bad = client.post(
        "/api/documents", files=[("files", ("x.exe", b"abc", "application/octet-stream"))]
    )
    assert bad.status_code == 415


def test_list_detail_and_filters(client):
    doc = upload(client)
    process_all(client)
    listing = client.get("/api/documents", params={"status": "needs_review"}).json()
    assert listing["total"] == 1
    item = listing["items"][0]
    assert item["vendor_name"] == "Acme Ltd" and item["total"] == "110.00"
    assert item["min_confidence"] == 0.5
    assert listing["counts"]["needs_review"] == 1 and listing["counts"]["all"] == 1
    assert client.get("/api/documents", params={"q": "acme"}).json()["total"] == 1
    assert client.get("/api/documents", params={"q": "nomatch"}).json()["total"] == 0
    assert client.get("/api/documents", params={"status": "approved"}).json()["total"] == 0

    d = client.get(f"/api/documents/{doc['id']}").json()
    assert d["extraction"]["data"]["vendor_name"] == "Acme Ltd"
    assert d["extraction"]["boxes"]["vendor_name"][0]["x1"] == 0.4
    assert d["trace"][0]["node"] == "extract"
    assert d["history"] == [
        {"version": 1, "source": "machine", "created_at": d["history"][0]["created_at"]}
    ]
    assert client.get("/api/documents/9999").status_code == 404


def test_page_image(client):
    doc = upload(client)
    r = client.get(f"/api/documents/{doc['id']}/pages/1.png")
    assert r.status_code == 200 and r.content[:4] == b"\x89PNG"
    assert client.get(f"/api/documents/{doc['id']}/pages/2.png").status_code == 404


def test_patch_creates_human_version_and_corrections(client):
    doc = upload(client)
    process_all(client)
    r = client.patch(
        f"/api/documents/{doc['id']}",
        json={
            "fields": {"vendor_name": "Acme Limited", "total": "110.00", "tax": "10.50"},
            "line_items": [
                {
                    "description": "Widget",
                    "quantity": "2",
                    "unit_price": "55.00",
                    "amount": "110.00",
                }
            ],
        },
    )
    assert r.status_code == 200, r.text
    d = r.json()
    ext = d["extraction"]
    assert ext["version"] == 2 and ext["source"] == "human"
    assert ext["data"]["vendor_name"] == "Acme Limited" and ext["data"]["tax"] == "10.50"
    assert ext["confidence"]["vendor_name"] == 1.0
    # subtotal + tax no longer equals total, so the edited tax is not fully trusted
    assert ext["confidence"]["tax"] == 0.5
    assert ext["confidence"]["total"] == 0.5  # untouched field keeps machine confidence
    assert [h["source"] for h in d["history"]] == ["machine", "human"]

    with db.conn_ctx(client.db_url) as conn:
        rows = conn.execute("SELECT * FROM corrections ORDER BY field").fetchall()
    got = {(r["field"], r["old_value"], r["new_value"]) for r in rows}
    assert ("vendor_name", "Acme Ltd", "Acme Limited") in got
    assert ("tax", "10.00", "10.50") in got
    assert ("line_items.0.unit_price", "50.00", "55.00") in got
    assert ("line_items.0.amount", "100.00", "110.00") in got
    assert ("total", "110.00", "110.00") not in got  # unchanged value is not a correction
    assert all(r["vendor_name"] == "Acme Limited" for r in rows)


def test_patch_without_changes_is_noop(client):
    doc = upload(client)
    process_all(client)
    d = client.patch(
        f"/api/documents/{doc['id']}", json={"fields": {"vendor_name": "Acme Ltd"}}
    ).json()
    assert d["extraction"]["version"] == 1


def test_patch_validation_errors(client):
    doc = upload(client)
    process_all(client)
    assert (
        client.patch(f"/api/documents/{doc['id']}", json={"fields": {"nope": "x"}}).status_code
        == 422
    )
    assert (
        client.patch(
            f"/api/documents/{doc['id']}", json={"fields": {"issue_date": "not-a-date"}}
        ).status_code
        == 422
    )
    assert client.patch("/api/documents/999", json={"fields": {}}).status_code == 404


def test_patch_reruns_validation(client, monkeypatch):
    seen = []

    def fake_validate(doc: Document):
        seen.append(doc.total)
        return []

    monkeypatch.setattr("docextract.api.app.revalidate", fake_validate)
    doc = upload(client)
    process_all(client)
    d = client.patch(f"/api/documents/{doc['id']}", json={"fields": {"total": "111.00"}}).json()
    assert seen == [Decimal("111.00")]
    assert d["extraction"]["issues"] == []


def test_patch_real_validation_flags_sum_mismatch(client):
    doc = upload(client)
    process_all(client)
    d = client.patch(f"/api/documents/{doc['id']}", json={"fields": {"total": "999.00"}}).json()
    assert any("total" in i["fields"] for i in d["extraction"]["issues"])
    d = client.patch(f"/api/documents/{doc['id']}", json={"fields": {"total": "110.00"}}).json()
    assert d["extraction"]["issues"] == []


def test_corrections_feed_few_shot_store(client):
    doc = upload(client)
    process_all(client)
    client.patch(f"/api/documents/{doc['id']}", json={"fields": {"tax": "10.50"}})
    store = db.PgFewShotStore(client.db_url)
    hits = store.examples_for("Acme Ltd\nInvoice INV-9\nTotal 1.00")
    assert len(hits) == 1 and hits[0].fields["tax"] == "10.50"
    assert store.examples_for("Totally Different Corp\nInvoice") == []


def test_approve_export_and_stats(client):
    a = upload(client, make_pdf("a"))
    b = upload(client, make_pdf("b"))
    process_all(client)
    assert client.get("/api/export.json").json() == []
    r = client.post(f"/api/documents/{a['id']}/approve")
    assert r.json()["status"] == "approved"
    rows = client.get("/api/export.json").json()
    assert [x["id"] for x in rows] == [a["id"]] and rows[0]["vendor_name"] == "Acme Ltd"
    csv_text = client.get("/api/export.csv").text
    assert csv_text.splitlines()[0].startswith("id,filename,status") and "Acme Ltd" in csv_text
    stats = client.get("/api/stats").json()
    assert stats["counts"] == {"approved": 1, "needs_review": 1}
    assert stats["total"] == 2 and stats["docs_today"] == 2
    assert stats["avg_cost_usd"] == pytest.approx(0.001)
    assert client.post(f"/api/documents/{b['id']}/approve").status_code == 200


def test_approve_requires_extraction(client):
    doc = upload(client)
    assert client.post(f"/api/documents/{doc['id']}/approve").status_code == 409


def test_reprocess_requeues(client):
    doc = upload(client)
    process_all(client)
    assert client.post(f"/api/documents/{doc['id']}/reprocess").json()["status"] == "queued"
    assert (
        client.post(f"/api/documents/{doc['id']}/reprocess").status_code == 200
    )  # no duplicate job
    with db.conn_ctx(client.db_url) as conn:
        assert (
            conn.execute("SELECT count(*) AS n FROM jobs WHERE status='queued'").fetchone()["n"]
            == 1
        )
    process_all(client, vendor="New Vendor")
    d = client.get(f"/api/documents/{doc['id']}").json()
    assert (
        d["extraction"]["version"] == 2 and d["extraction"]["data"]["vendor_name"] == "New Vendor"
    )


def test_human_edit_that_breaks_the_math_is_not_fully_trusted(client):
    doc = upload(client)
    process_all(client)
    r = client.patch(f"/api/documents/{doc['id']}", json={"fields": {"total": "999.00"}})
    assert r.status_code == 200, r.text
    ext = r.json()["extraction"]
    assert any("total" in (i.get("fields") or []) for i in ext["issues"])
    assert ext["confidence"]["total"] <= 0.5
