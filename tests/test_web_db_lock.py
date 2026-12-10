"""Read-only requests must not wait on a writer: no schema write on every connection."""

from __future__ import annotations

import sqlite3
import threading
import time

import pytest
from fastapi.testclient import TestClient

from jobhunt import db as db_module
from jobhunt import setup_state
from jobhunt.web.app import app, get_db_path


@pytest.fixture
def locked_http(tmp_path, monkeypatch):
    root = tmp_path / "home"
    root.mkdir()
    monkeypatch.setenv("JOBHUNT_HOME", str(root))
    monkeypatch.setattr(setup_state, "_PROC", None)
    db_path = root / "data" / "jobhunt.db"
    db_module.connect(db_path).close()
    app.dependency_overrides[get_db_path] = lambda: db_path
    try:
        yield TestClient(app), db_path
    finally:
        app.dependency_overrides.clear()


def test_reads_do_not_block_while_writer_holds_exclusive_lock(locked_http):
    client, db_path = locked_http
    writer = sqlite3.connect(str(db_path), isolation_level=None)
    writer.execute("BEGIN EXCLUSIVE")
    release = threading.Timer(3.0, lambda: writer.execute("ROLLBACK"))
    release.start()
    try:
        for path in ("/api/setup", "/api/today", "/api/board"):
            started = time.monotonic()
            response = client.get(path)
            elapsed = time.monotonic() - started
            assert response.status_code == 200, path
            assert elapsed < 2.0, f"{path} took {elapsed:.1f}s while a writer held the lock"
    finally:
        release.cancel()
        try:
            writer.execute("ROLLBACK")
        except sqlite3.OperationalError:
            pass
        writer.close()


def test_first_run_concurrent_connects_to_a_fresh_db_never_report_locked(tmp_path):
    """A new install's first page load opens several connections at once. Racing to switch a
    fresh file to WAL used to fail one of them with 'database is locked' (a 500 toast)."""
    import threading

    from jobhunt import db as db_module

    path = tmp_path / "fresh" / "jobhunt.db"
    errors: list[BaseException] = []
    start = threading.Barrier(8)

    def open_one():
        try:
            start.wait()
            conn = db_module.connect(path)
            conn.execute("SELECT count(*) FROM postings").fetchone()
            conn.close()
        except BaseException as exc:  # noqa: BLE001 - collected and asserted below
            errors.append(exc)

    threads = [threading.Thread(target=open_one) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert errors == []
    conn = db_module.connect(path)
    assert db_module._is_wal(conn)
    assert db_module._user_version(conn) >= db_module.SCHEMA_VERSION
    conn.close()
