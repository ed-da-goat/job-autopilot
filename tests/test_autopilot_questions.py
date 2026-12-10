# ruff: noqa: F811
"""Questions holding up applications: grouping, answering, re-queueing (no browser)."""

from __future__ import annotations

import json

import pytest

from jobhunt import autopilot_state, db
from jobhunt.apply_assist import profile_store, questions as qa, solve
from jobhunt.apply_assist.schema import FieldSpec
from tests.test_autopilot_api import http  # noqa: F401  # the fixture


def _park(home, pid, company, blockers, status="blocked"):
    root = home / "data" / "autoapply"
    root.mkdir(parents=True, exist_ok=True)
    row = {"posting_id": pid, "company": company, "title": "Analyst", "url": f"https://x.example/{pid}",
           "status": status, "reason": "; ".join(blockers)[:300], "question": "", "blockers": blockers, "at": "2026-12-01"}
    with (root / "needs-you.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row) + "\n")
    blocked = json.loads((root / "blocked.json").read_text()) if (root / "blocked.json").exists() else {}
    blocked[str(pid)] = {"reason": "x", "at": "2026-12-01T00:00:00+00:00"}
    (root / "blocked.json").write_text(json.dumps(blocked), encoding="utf-8")
    return root


ONSITE = "required field needs a human: Are you open to working in-person at our office? (no stored answer for 'onsite_ok')"
CUSTOM = "required field needs a human: Do you hold an active security clearance? * (unrecognized field)"
CONSENT = "required field needs a human: I consent to the storage of my data (unrecognized field)"
ESSAY = "required field needs a human: Why do you want to work here? (unrecognized field)"


def _qs(http):
    return {q["id"]: q for q in http.get("/api/autopilot").json()["questions"]}


def test_grouped_by_question_sorted_and_standard_listed(http):
    home = autopilot_state._home()
    _park(home, 1, "Acme", [ONSITE, CUSTOM, CONSENT, ESSAY])
    _park(home, 2, "Beta", [ONSITE])
    got = http.get("/api/autopilot").json()["questions"]
    assert got[0]["id"] == "onsite_ok" and got[0]["blocks"] == 2 and got[0]["kind"] == "yesno"
    assert got[0]["companies"] == ["Acme", "Beta"] and got[0]["key"] == "onsite_ok"
    ids = [q["id"] for q in got]
    assert "custom:do you hold an active security clearance" in ids
    assert not any("consent" in i or "why do you" in i for i in ids)  # never offered
    assert [q["blocks"] for q in got] == sorted((q["blocks"] for q in got), reverse=True)
    assert {"sponsorship", "work_authorization", "how_heard"} <= set(ids)  # standard, blocks 0
    assert _qs(http)["sponsorship"]["blocks"] == 0


def test_answer_stores_requeues_and_never_submits(http):
    home = autopilot_state._home()
    root = _park(home, 1, "Acme", [ONSITE])
    _park(home, 2, "Beta", [ONSITE, CUSTOM])
    r = http.post("/api/autopilot/answer", json={"id": "onsite_ok", "value": "yes"})
    assert r.status_code == 200
    conn = db.connect(autopilot_state.paths.db_path() if hasattr(autopilot_state.paths, "db_path") else home / "data" / "jobhunt.db")
    assert profile_store.get_answers(conn)["onsite_ok"] == "Yes"
    blocked = json.loads((root / "blocked.json").read_text())
    assert blocked == {}  # both park markers cleared
    ids = [n["posting_id"] for n in r.json()["needs_you"]]
    assert ids == [2]  # posting 1 had nothing else to answer; posting 2 still has a question
    assert "onsite_ok" not in _qs(http) and "custom:do you hold an active security clearance" in _qs(http)
    assert not (root / "submitted").exists()


def test_refuses_consent_essay_and_bad_input(http):
    home = autopilot_state._home()
    _park(home, 1, "Acme", [CONSENT, ESSAY])
    for qid in (qa.custom_key("I consent to the storage of my data"), qa.custom_key("Why do you want to work here?")):
        r = http.post("/api/autopilot/answer", json={"id": qid, "value": "Yes"})
        assert r.status_code == 400 and "on the form yourself" in r.json()["error"]
    assert http.post("/api/autopilot/answer", json={"id": "gender", "value": "Male"}).status_code == 400
    assert http.post("/api/autopilot/answer", json={"id": "onsite_ok", "value": "maybe"}).status_code == 400
    assert http.post("/api/autopilot/answer", json={"id": "onsite_ok", "value": " "}).status_code == 400
    assert http.post("/api/autopilot/answer", json={"id": "nope", "value": "x"}).status_code == 400


def test_answer_refused_while_a_run_is_going(http, monkeypatch):
    monkeypatch.setattr(autopilot_state, "_refresh_run", lambda conn: {"state": "running"})
    assert http.post("/api/autopilot/answer", json={"id": "sponsorship", "value": "No"}).status_code == 409


def test_submit_marker_postings_are_not_requeued(http):
    home = autopilot_state._home()
    root = _park(home, 5, "Acme", [ONSITE])
    (root / "submitted").mkdir()
    (root / "submitted" / "5.json").write_text(json.dumps({"status": "handed_off"}))
    assert http.post("/api/autopilot/answer", json={"id": "onsite_ok", "value": "No"}).status_code == 200
    assert "5" in json.loads((root / "blocked.json").read_text())


def test_blocker_label_round_trip_survives_clip_and_asterisk():
    live = "Do you currently hold an active (TS/SCI) security clearance with the US government today? *"
    clipped = live[:117] + "..."
    a = qa.question_from_blocker(f"required field needs a human: {clipped} (unrecognized field)")
    b = qa.question_from_blocker(f"required question is unanswered: {live}")
    assert qa.custom_key(a[0]) == qa.custom_key(b[0]) == qa.custom_key(live)
    assert qa.refusal(qa.custom_key("Other")) and qa.refusal(qa.custom_key("If yes, please explain"))


def test_solver_fills_a_later_form_with_the_same_label_only():
    key = qa.custom_key("Do you hold an active security clearance?")
    answers = {key: "No"}
    text = FieldSpec(selector="#a", kind="text", label="Do you hold an active security clearance? *", required=True)
    pick = FieldSpec(selector="#b", kind="radio", label="Do you hold an active security clearance?", options=["Yes", "No"], required=True)
    other = FieldSpec(selector="#c", kind="text", label="Do you hold a passport", required=True)
    area = FieldSpec(selector="#d", kind="textarea", label="Do you hold an active security clearance?", required=True)
    res = solve.resolve([text, pick, other, area], answers, None, autoapply=True)
    assert [(r.action, r.value) for r in res] == [("fill", "No"), ("fill", "No"), ("ask", None), ("ask", None)]
    assert res[0].semantic_key == key
    from jobhunt.apply_assist import provenance
    assert provenance.source_of(res[0], answers, None) == "stored"


def test_custom_key_is_stored_by_profile_store(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    profile_store.set_answer(conn, "custom:some question here", "x")
    with pytest.raises(ValueError):
        profile_store.set_answer(conn, "not a key", "x")


def test_every_engine_reason_has_a_plain_line():
    from jobhunt.needs_you_text import FALLBACK, plain_items

    cases = {
        "required field was skipped: Resume (unsupported kind)": "Answer: Resume",
        "required field failed to fill: Phone (boom)": "Answer: Phone",
        "required field did not stick after filling: Spanish (SPA)": "Answer: Spanish (SPA)",
        "required question is unanswered: Why us? *": "Answer: Why us?",
        "required question the gate cannot read: Pick one": "Answer: Pick one",
        "AI-drafted answer is never auto-submitted: Why us?": "Answer: Why us?",
        'honesty gate: no answer from you stands behind "Do you hold a clearance?" '
        "(source: none recorded); answer it yourself": "Answer: Do you hold a clearance?",
        "bot challenge: reCAPTCHA": "Solve the CAPTCHA on the form",
        "human check after the click, not interacted with: reCAPTCHA":
            "Finish the human check on the form (CAPTCHA or emailed code), then send it",
        "sign-in / create-account wall: page says \"Create account\"": "Sign in on the company site",
        "already attempted: marker /x exists (status clicking); never clicked a second time":
            "Check whether you already applied, and mark it in the app if you did",
        "resume upload failed (Resume): nope": "Attach your resume on the form",
        "no resume upload was recorded: the form's resume input was never filled":
            "Attach your resume on the form",
        "the application WAS submitted but the DB record failed (X: y): fix the DB record by hand":
            "Mark it as applied in the app: the site took it",
        "no confirmation page seen within 10 min of the handoff":
            "Check whether you sent it: the form was handed to you and no confirmation was seen",
        "ATS 'workday' is not one of greenhouse": "This job site is not supported yet: apply by hand",
        "fill error: boom": FALLBACK,
        "Error: browser crashed": FALLBACK,
    }
    for reason, want in cases.items():
        assert plain_items({"reason": reason}) == [want], reason
    assert plain_items({}) == [FALLBACK]
