from __future__ import annotations

import threading

from dbfixtures import db_url, fake_result  # noqa: F401

from docextract import db, worker


def _add_doc(conn, name="a.pdf", sha="a" * 64):
    row, dup = db.create_document(
        conn, filename=name, sha256=sha, content_type="application/pdf", storage_path="/tmp/x.pdf"
    )
    assert not dup
    return row


def test_worker_processes_job(db_url):  # noqa: F811
    with db.conn_ctx(db_url) as conn:
        doc = _add_doc(conn)
        assert worker.work_once(conn, lambda p, s: fake_result()) is True
        assert worker.work_once(conn, lambda p, s: fake_result()) is False  # queue empty
        d = db.get_document(conn, doc["id"])
        assert d["status"] == "needs_review"
        assert d["processed_at"] is not None
        ext = db.latest_extraction(conn, doc["id"])
        assert ext["version"] == 1 and ext["source"] == "machine"
        assert ext["data"]["vendor_name"] == "Acme Ltd"
        assert ext["data"]["total"] == "110.00"
        job = conn.execute("SELECT * FROM jobs").fetchone()
        assert job["status"] == "done"


def test_worker_retries_then_fails(db_url):  # noqa: F811
    calls = []

    def boom(path, store):
        calls.append(1)
        raise RuntimeError("llm down")

    with db.conn_ctx(db_url) as conn:
        doc = _add_doc(conn)
        for attempt in (1, 2):
            assert worker.work_once(conn, boom, backoff_seconds=0) is True
            job = conn.execute("SELECT * FROM jobs").fetchone()
            assert job["status"] == "queued" and job["attempts"] == attempt
            assert db.get_document(conn, doc["id"])["status"] == "queued"
        assert worker.work_once(conn, boom, backoff_seconds=0) is True
        job = conn.execute("SELECT * FROM jobs").fetchone()
        assert job["status"] == "failed" and job["attempts"] == 3 and job["failed_at"]
        d = db.get_document(conn, doc["id"])
        assert d["status"] == "failed" and "llm down" in d["error"]
        assert worker.work_once(conn, boom, backoff_seconds=0) is False
    assert len(calls) == 3


def test_retry_succeeds_after_failure(db_url):  # noqa: F811
    state = {"n": 0}

    def flaky(path, store):
        state["n"] += 1
        if state["n"] == 1:
            raise RuntimeError("transient")
        return fake_result(status="auto_approved")

    with db.conn_ctx(db_url) as conn:
        doc = _add_doc(conn)
        worker.work_once(conn, flaky, backoff_seconds=0)
        worker.work_once(conn, flaky, backoff_seconds=0)
        assert db.get_document(conn, doc["id"])["status"] == "auto_approved"


def test_backoff_delays_retry(db_url):  # noqa: F811
    def boom(path, store):
        raise RuntimeError("x")

    with db.conn_ctx(db_url) as conn:
        _add_doc(conn)
        worker.work_once(conn, boom, backoff_seconds=60)
        assert worker.work_once(conn, boom) is False  # not runnable yet


def test_skip_locked_gives_each_job_to_one_worker(db_url):  # noqa: F811
    with db.conn_ctx(db_url) as conn:
        for i in range(6):
            _add_doc(conn, f"{i}.pdf", f"{i:064d}")
    seen: list[int] = []
    lock = threading.Lock()

    def run():
        with db.conn_ctx(db_url) as c:
            while (job := db.claim_job(c)) is not None:
                with lock:
                    seen.append(job["id"])
                db.complete_job(c, job["id"])

    threads = [threading.Thread(target=run) for _ in range(3)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(seen) == list(range(1, 7))


def test_stale_running_job_is_recovered(db_url):  # noqa: F811
    with db.conn_ctx(db_url) as conn:
        _add_doc(conn)
        job = db.claim_job(conn)
        assert job is not None and db.claim_job(conn) is None
        conn.execute("UPDATE jobs SET locked_at = now() - interval '1 hour'")
        again = db.claim_job(conn)
        assert again is not None and again["id"] == job["id"]


def test_reset_refuses_non_test_database():
    import pytest
    from dbfixtures import TEST_URL

    with db.conn_ctx(TEST_URL.rsplit("/", 1)[0] + "/postgres") as conn, pytest.raises(RuntimeError):
        db.reset_database_for_tests(conn)
