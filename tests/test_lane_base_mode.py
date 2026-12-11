"""The path a brother takes: base resume mode, no AI, the real autoapply lane over a local form.

`[resume] mode = "base"` uploads the student's own `data/resume.pdf`. These tests run the real lane
(`autoapply.run_autoapply`) against a synthetic form served on localhost: a dry run records
`dry_run_ok` and clicks nothing, and an armed `submit = "click"` run clicks Submit exactly once.
The twin of the tailor-mode lane tests in test_form_corpus.py.
"""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest

from jobhunt import autoapply, db, eligibility
from jobhunt.apply_assist import profile_store, submit, submitwatch
from tests import forms_oracle as oracle
from tests.test_form_corpus import _APPLY, SYNTHETIC, _Fixtures

sync_api = pytest.importorskip("playwright.sync_api")

SERVER = _Fixtures()


@pytest.fixture(scope="module")
def browser():
    SERVER.start()
    rules = ", ".join(f"MAP {h} 127.0.0.1:{SERVER.port}" for h in _APPLY.values()) + ", MAP * ~NOTFOUND"
    driver = sync_api.sync_playwright().start()
    launched = None
    try:
        for extra in ({"channel": "chrome"}, {}):
            try:
                launched = driver.chromium.launch(
                    headless=True,
                    args=["--disable-updater-scheduler", "--ignore-certificate-errors", f"--host-resolver-rules={rules}"],
                    **extra,
                )
                break
            except Exception:  # noqa: BLE001 - try the next browser
                continue
        if launched is None:
            pytest.skip("no browser launched")
        yield launched
    finally:
        if launched is not None:
            launched.close()
        driver.stop()
        SERVER.server.shutdown()


@pytest.fixture(autouse=True)
def _engine_setup(monkeypatch):
    monkeypatch.setattr(submit, "CONFIRM_TIMEOUT_S", 3.0)
    monkeypatch.setattr(submit, "_POLL_INTERVAL_S", 0.1)
    monkeypatch.setattr(submit, "_readiness_blockers", lambda conn, pid: [])
    monkeypatch.setattr(submitwatch, "record_submission", lambda *a, **k: ("confirmed", []))
    monkeypatch.setattr(submitwatch, "record_blockers", lambda conn, pid: [])
    monkeypatch.setenv("JOBHUNT_CLAUDE_BIN", "/nonexistent")  # a brother has no AI


def _setup(monkeypatch, tmp_path: Path, *, armed: bool, with_pdf: bool = True):
    """A fresh home: `data/resume.pdf` (the upload the Setup page saves), stored answers, one
    Atlanta posting in the lane pool (no funnel row, no match report, no tailored PDF)."""
    monkeypatch.chdir(tmp_path)
    prefs = eligibility.load_preferences()
    prefs = dataclasses.replace(
        prefs,
        autoapply=dataclasses.replace(prefs.autoapply, submit="click"),
        resume=dataclasses.replace(prefs.resume, mode="base", base_pdf="data/resume.pdf"),
    )
    monkeypatch.setattr(eligibility, "user_preferences", lambda: prefs)
    conn = db.connect(tmp_path / "base.db")
    for key, value in oracle.PROFILE.items():
        try:
            profile_store.set_answer(conn, key, value)
        except ValueError:
            pass  # a key the tool does not store
    root = tmp_path / "data" / "autoapply"
    root.mkdir(parents=True)
    if with_pdf:
        (tmp_path / "data" / "resume.pdf").write_bytes(b"%PDF-1.4\n% brother resume\n" + b"0" * 2000)
    if armed:
        stamp = "2026-01-01T00:00:00+00:00"
        runs = [{"posting_id": 9000 + i, "at": stamp, "status": "dry_run_ok", "reviewable": True,
                 "ats": ("greenhouse", "lever", "ashby")[i % 3]} for i in range(10)]
        autoapply.save_state(root, {"dry_runs": runs, "armed_at": stamp, "armed_note": "test"})
    url = f"https://job-boards.greenhouse.io:{SERVER.port}/acme/jobs/1"
    conn.execute(
        "INSERT INTO postings (source, source_posting_id, company, title, location, url, posted_at, "
        "raw_json, status, first_seen_at, last_seen_at) VALUES ('greenhouse', 'p0', 'Acme', ?, "
        "'Atlanta, GA', ?, '2026-10-01', '{}', 'active', '2026-10-01', '2026-10-01')",
        (TITLE, url),
    )
    conn.commit()
    pid = conn.execute("SELECT id FROM postings WHERE source_posting_id = 'p0'").fetchone()["id"]
    cfg = autoapply.AutoApplyConfig(hard_req_filter=False, resume_mode="base", base_pdf="data/resume.pdf")
    assert cfg.handoff is False and cfg.resume_mode == "base"
    return conn, root, pid, cfg


TITLE = "Software Engineer"


def _run(browser, conn, root, cfg):
    SERVER.html = SYNTHETIC["synthetic-gh-plain"][1]
    SERVER.posts = []
    context = browser.new_context(viewport={"width": 1200, "height": 900})
    context.set_default_timeout(10_000)

    class _Handle:
        def stop(self):
            pass

    def no_ai(*args, **kwargs):
        raise AssertionError("base mode must never call the AI tailor")

    summary = autoapply.run_autoapply(
        conn, cfg=cfg, root=root, browser_fn=lambda: (_Handle(), context, False),
        posting_answers_fn=lambda c, pid: {}, sleep_fn=lambda s: None, tailor_fn=no_ai,
    )
    return summary, list(SERVER.posts)


def _ledger(root: Path) -> list[dict]:
    path = root / "outcomes.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def test_base_mode_dry_run_fills_the_form_with_the_students_pdf_and_clicks_nothing(browser, tmp_path, monkeypatch):
    conn, root, pid, cfg = _setup(monkeypatch, tmp_path, armed=False)
    try:
        summary, posts = _run(browser, conn, root, cfg)
        assert summary["mode"] == "dry"
        assert posts == []  # nothing was clicked
        assert [(r["posting_id"], r["status"]) for r in _ledger(root)] == [(pid, "dry_run_ok")]
        assert not (root / "submitted").exists()
    finally:
        conn.close()


def test_base_mode_armed_click_mode_clicks_exactly_once(browser, tmp_path, monkeypatch):
    conn, root, pid, cfg = _setup(monkeypatch, tmp_path, armed=True)
    try:
        summary, posts = _run(browser, conn, root, cfg)
        assert summary["mode"] == "live"
        assert len(posts) == 1  # exactly one Submit click reached the form's POST
        assert [(r["posting_id"], r["status"]) for r in _ledger(root)] == [(pid, "submitted")]
        assert (root / "submitted" / f"{pid}.json").exists()
    finally:
        conn.close()


def test_base_mode_without_a_resume_pdf_stops_before_any_page_opens(browser, tmp_path, monkeypatch):
    conn, root, pid, cfg = _setup(monkeypatch, tmp_path, armed=False, with_pdf=False)
    try:
        summary, posts = _run(browser, conn, root, cfg)
        assert posts == []
        assert [r for r in _ledger(root) if r["status"] in ("dry_run_ok", "submitted")] == []
        assert "resume" in json.dumps(summary).lower()
    finally:
        conn.close()
