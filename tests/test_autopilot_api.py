"""Autopilot HTTP routes and state (jobhunt/autopilot_state.py); no browser, no OS scheduler."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from jobhunt import autopilot_state, schedule, setup_state
from jobhunt.web.app import app, get_db_path

from tests.test_setup_state import FakeProc


@pytest.fixture
def http(tmp_path, monkeypatch):
    root = tmp_path / "home"
    root.mkdir()
    monkeypatch.setenv("JOBHUNT_HOME", str(root))
    monkeypatch.setattr(setup_state, "_PROC", None)
    monkeypatch.setattr(autopilot_state, "_PROC", None)
    monkeypatch.setattr(schedule, "status", lambda: {"installed": False, "how": "cron"})
    monkeypatch.setattr(schedule, "install", lambda t: None)
    monkeypatch.setattr(schedule, "remove", lambda: None)
    db_path = root / "data" / "jobhunt.db"
    app.dependency_overrides[get_db_path] = lambda: db_path
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def seed_dry_runs(home, n):
    root = home / "data" / "autoapply"
    root.mkdir(parents=True, exist_ok=True)
    runs = [{"posting_id": i, "at": "2026-01-01T00:00:00Z", "status": "dry_run_ok", "ats": "greenhouse"} for i in range(n)]
    (root / "state.json").write_text(json.dumps({"dry_runs": runs}), encoding="utf-8")


def home_of(http):
    return autopilot_state._home()


def test_get_state_shape(http):
    body = http.get("/api/autopilot").json()
    assert set(body) == {"armed", "armed_at", "submit", "dry_runs", "caps", "browser", "today", "run", "schedule", "recent", "needs_you", "questions"}
    assert body["armed"] is False
    assert body["dry_runs"] == {"done": 0, "needed": 10}
    assert body["caps"] == {"daily": 25, "per_company_30d": 3, "max_daily": 100}
    assert body["run"]["state"] == "idle"
    assert body["submit"] == "handoff"
    assert body["schedule"]["enabled"] is False


def test_caps_save_and_validation(http):
    ok = http.post("/api/autopilot/caps", json={"daily": 40, "per_company_30d": 2})
    assert ok.status_code == 200
    assert ok.json()["caps"]["daily"] == 40 and ok.json()["caps"]["per_company_30d"] == 2
    assert http.get("/api/autopilot").json()["caps"]["daily"] == 40
    for bad in ({"daily": 0, "per_company_30d": 2}, {"daily": 101, "per_company_30d": 2},
                {"daily": 5, "per_company_30d": 4}, {"daily": 5, "per_company_30d": 0},
                {"daily": "5", "per_company_30d": 1}, {"daily": True, "per_company_30d": 1}, {}):
        r = http.post("/api/autopilot/caps", json=bad)
        assert r.status_code == 422 and r.json()["errors"], bad
    assert http.get("/api/autopilot").json()["caps"]["daily"] == 40


def test_browser_setting_round_trip_and_env_override(http, monkeypatch):
    monkeypatch.delenv("JOBHUNT_BROWSER_BACKGROUND", raising=False)
    assert http.get("/api/autopilot").json()["browser"] == {"background": False, "locked": False}
    on = http.post("/api/autopilot/browser", json={"background": True})
    assert on.status_code == 200 and on.json()["browser"]["background"] is True
    assert http.get("/api/autopilot").json()["browser"]["background"] is True
    for bad in ({}, {"background": "yes"}, {"background": 1}):
        assert http.post("/api/autopilot/browser", json=bad).status_code == 422
    monkeypatch.setenv("JOBHUNT_BROWSER_BACKGROUND", "0")
    assert http.get("/api/autopilot").json()["browser"] == {"background": False, "locked": True}
    monkeypatch.setenv("JOBHUNT_BROWSER_BACKGROUND", "1")
    http.post("/api/autopilot/browser", json={"background": False})
    assert http.get("/api/autopilot").json()["browser"] == {"background": True, "locked": True}


def test_run_subprocess_gets_the_background_setting(http, monkeypatch):
    monkeypatch.delenv("JOBHUNT_BROWSER_BACKGROUND", raising=False)
    seen = []

    def fake_popen(argv, **kw):
        seen.append(kw["env"]["JOBHUNT_BROWSER_BACKGROUND"])
        return FakeProc()

    monkeypatch.setattr(autopilot_state.subprocess, "Popen", fake_popen)
    http.post("/api/autopilot/browser", json={"background": True})
    http.post("/api/autopilot/practice")
    assert seen == ["1"]


def test_arm_refused_before_ten_dry_runs(http):
    r = http.post("/api/autopilot/arm", json={"submit": "handoff", "statement": "I approve"})
    assert r.status_code == 400
    assert "dry runs" in r.json()["error"]
    assert http.get("/api/autopilot").json()["armed"] is False


def test_arm_refused_with_empty_statement_and_bad_mode(http):
    seed_dry_runs(home_of(http), 10)
    assert http.post("/api/autopilot/arm", json={"submit": "click", "statement": "  "}).status_code == 400
    assert http.post("/api/autopilot/arm", json={"submit": "click"}).status_code == 400
    assert http.post("/api/autopilot/arm", json={"submit": "yolo", "statement": "ok"}).status_code == 400
    assert http.post("/api/autopilot/arm", json=None).status_code == 400
    assert http.get("/api/autopilot").json()["armed"] is False


def test_arm_and_disarm_after_ten_dry_runs(http):
    seed_dry_runs(home_of(http), 10)
    r = http.post("/api/autopilot/arm", json={"submit": "click", "statement": "I approve this"})
    assert r.status_code == 200
    body = r.json()
    assert body["armed"] is True and body["armed_at"] and body["submit"] == "click"
    assert body["dry_runs"]["done"] == 10
    off = http.post("/api/autopilot/disarm")
    assert off.status_code == 200 and off.json()["armed"] is False


class Spawned:
    def __init__(self):
        self.calls = []

    def __call__(self, argv, **kwargs):
        self.calls.append(argv)
        return FakeProc()


def test_practice_starts_one_run_and_serialises(http, monkeypatch):
    spawned = Spawned()
    monkeypatch.setattr(autopilot_state.subprocess, "Popen", spawned)
    r = http.post("/api/autopilot/practice")
    assert r.status_code == 200 and r.json()["run"]["state"] == "running" and r.json()["run"]["kind"] == "practice"
    assert spawned.calls[0][-4:] == ["autoapply", "run", "--limit", "10"]
    assert http.post("/api/autopilot/practice").status_code == 409
    assert http.post("/api/autopilot/run").status_code == 409
    assert http.post("/api/setup/find-jobs").status_code in (400, 409)
    assert len(spawned.calls) == 1


def test_practice_finishes(http, monkeypatch):
    monkeypatch.setattr(autopilot_state.subprocess, "Popen", lambda *a, **k: FakeProc(code=0))
    http.post("/api/autopilot/practice")
    run = http.get("/api/autopilot").json()["run"]
    assert run["state"] == "done" and run["finished_at"]
    monkeypatch.setattr(autopilot_state.subprocess, "Popen", lambda *a, **k: FakeProc(code=1))
    http.post("/api/autopilot/practice")
    assert http.get("/api/autopilot").json()["run"]["state"] == "failed"


def test_find_jobs_running_blocks_practice(http, monkeypatch):
    monkeypatch.setattr(setup_state, "_refresh_job", lambda conn: {"state": "running"})
    assert http.post("/api/autopilot/practice").status_code == 409


def test_real_run_needs_arming(http, monkeypatch):
    spawned = Spawned()
    monkeypatch.setattr(autopilot_state.subprocess, "Popen", spawned)
    assert http.post("/api/autopilot/run").status_code == 400
    assert spawned.calls == []
    seed_dry_runs(home_of(http), 10)
    http.post("/api/autopilot/arm", json={"submit": "handoff", "statement": "go"})
    r = http.post("/api/autopilot/run")
    assert r.status_code == 200 and r.json()["run"]["kind"] == "real"
    assert "--limit" not in spawned.calls[0]


def test_practice_refused_while_armed(http, monkeypatch):
    spawned = Spawned()
    monkeypatch.setattr(autopilot_state.subprocess, "Popen", spawned)
    seed_dry_runs(home_of(http), 10)
    http.post("/api/autopilot/arm", json={"submit": "handoff", "statement": "go"})
    assert http.post("/api/autopilot/practice").status_code == 400
    assert spawned.calls == []


def test_schedule_routes(http, monkeypatch):
    calls = []
    monkeypatch.setattr(schedule, "install", lambda t: calls.append(("on", t)))
    monkeypatch.setattr(schedule, "remove", lambda: calls.append(("off",)))
    on = http.post("/api/autopilot/schedule", json={"enabled": True, "time": "07:30"})
    assert on.status_code == 200 and on.json()["schedule"]["enabled"] is True and on.json()["schedule"]["time"] == "07:30"
    off = http.post("/api/autopilot/schedule", json={"enabled": False})
    assert off.status_code == 200 and off.json()["schedule"]["enabled"] is False
    assert off.json()["schedule"]["time"] == "07:30"
    assert calls == [("on", "07:30"), ("off",)]
    for bad in ({"enabled": "yes", "time": "07:30"}, {"enabled": True, "time": "25:00"}, {"enabled": True, "time": "7pm"}, {}):
        assert http.post("/api/autopilot/schedule", json=bad).status_code == 422, bad


def test_schedule_os_refusal_is_400(http, monkeypatch):
    def refuse(t):
        raise schedule.ScheduleError("The daily run could not be turned on.")

    monkeypatch.setattr(schedule, "install", refuse)
    r = http.post("/api/autopilot/schedule", json={"enabled": True, "time": "19:00"})
    assert r.status_code == 400 and r.json()["error"]
    assert http.get("/api/autopilot").json()["schedule"]["enabled"] is False


def test_screenshot_serves_only_under_autoapply(http, tmp_path):
    home = home_of(http)
    shots = home / "data" / "autoapply" / "shots"
    shots.mkdir(parents=True)
    (shots / "a.png").write_bytes(b"\x89PNG\r\n\x1a\nxx")
    (home / "secret.png").write_bytes(b"\x89PNG secret")
    ok = http.get("/api/autopilot/screenshot", params={"path": "shots/a.png"})
    assert ok.status_code == 200 and ok.headers["content-type"] == "image/png"
    outside = tmp_path / "outside.png"
    outside.write_bytes(b"x")
    (home / "data" / "autoapply" / "link.png").symlink_to(outside)
    (home / "data" / "autoapply" / "note.txt").write_text("hi")
    for bad in ("../../etc/passwd", "../../secret.png", "../secret.png", str(home / "secret.png"), "/etc/passwd",
                "link.png", "note.txt", "missing.png", "", "shots", "shots/../../../secret.png", "..\\x.png"):
        assert http.get("/api/autopilot/screenshot", params={"path": bad}).status_code == 404, bad


def test_cross_origin_post_blocked(http):
    r = http.post("/api/autopilot/disarm", headers={"Origin": "http://evil.example"})
    assert r.status_code == 403


def test_state_uses_the_engine_functions(http, monkeypatch):
    def status_summary(root, conn=None):
        return {"armed": False, "armed_at": "", "approved_text": "", "dry_runs_done": 7, "dry_runs_needed": 10,
                "submit_mode": "click", "today_submitted": 3, "today_parked": 2, "caps": {}}

    monkeypatch.setattr(autopilot_state.autoapply, "status_summary", status_summary)
    monkeypatch.setattr(autopilot_state.autoapply, "recent_outcomes", lambda conn, limit=50, root=None: [{"posting_id": 1, "outcome": "submitted"}])
    monkeypatch.setattr(autopilot_state.autoapply, "needs_you", lambda conn, root=None, detail=False: [{"posting_id": 2, "question": "Why?", "reason": "raw engine words"}])
    body = http.get("/api/autopilot").json()
    # `submit` is the preference this home's UI wrote, not the engine's import-time reading of it.
    assert body["dry_runs"]["done"] == 7 and body["submit"] == "handoff"
    assert body["today"] == {"submitted": 3, "parked": 2}
    assert body["recent"] == [{"posting_id": 1, "outcome": "submitted"}]
    assert body["needs_you"] == [
        {"posting_id": 2, "company": "", "title": "", "url": "", "items": ["Open the posting and finish it by hand"]}
    ]


def test_state_reads_the_engine_files(http):
    seed_dry_runs(home_of(http), 3)
    root = home_of(http) / "data" / "autoapply"
    rows = [
        {"posting_id": i, "company": "Co", "title": "Intern", "status": "dry_run_ok", "reason": "", "at": "2026-01-01T00:00:00Z"}
        for i in range(3)
    ]
    (root / "outcomes.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    ask = {"posting_id": 7, "company": "Acme", "title": "Intern", "url": "https://x.test/7", "reason": "needs a human", "question": "Why us?"}
    (root / "needs-you.jsonl").write_text(json.dumps(ask) + "\n", encoding="utf-8")
    body = http.get("/api/autopilot").json()
    assert body["dry_runs"]["done"] == 3
    assert len(body["recent"]) == 3 and body["recent"][0]["outcome"] == "dry_run"
    assert body["needs_you"] == [{
        **{k: ask[k] for k in ("posting_id", "company", "title", "url")},
        "items": ["Open the posting and finish it by hand"],
    }]
    assert "needs a human" not in json.dumps(body["needs_you"])  # the raw reason never reaches the page


def test_needs_you_shows_plain_items_and_never_the_raw_reason(http):
    root = home_of(http) / "data" / "autoapply"
    root.mkdir(parents=True, exist_ok=True)
    reason = (
        "required field needs a human: Are you open to working in-person at our office? "
        "(no stored answer for 'onsite_ok'); required field needs a human: Do you hold an active "
        "security clearance? * (unrecognized field); required field needs a human: Do you hold an "
        "active security clearance? * (unrecognized field); required checkbox is unchecked "
        "(consent, certification and acknowledgment boxes are never auto-checked): I consent to "
        "the storage of my data *; bot challenge: reCAPTCHA; sign-in wall: a visible password "
        "field is on the page; no confirmation page within 30s of the click; something new"
    )
    ask = {"posting_id": 9, "company": "Acme", "title": "Intern", "url": "https://x.test/9",
           "status": "blocked", "reason": reason, "question": "", "blockers": []}
    (root / "needs-you.jsonl").write_text(json.dumps(ask) + "\n", encoding="utf-8")
    [item] = http.get("/api/autopilot").json()["needs_you"]
    assert item["items"] == [
        "Answer: Are you open to working in-person at our office?",
        "Answer: Do you hold an active security clearance?",
        "Agree or decline on the form: I consent to the storage of my data",
        "Solve the CAPTCHA on the form",
        "Sign in on the company site",
        "Check the thank-you page: we clicked Send but saw no confirmation",
        "Open the posting and finish it by hand",
    ]
    assert set(item) == {"posting_id", "company", "title", "url", "items"}
