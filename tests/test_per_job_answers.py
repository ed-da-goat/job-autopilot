# ruff: noqa: F811
"""Answers the student gives for ONE posting: stored by (posting id, label), filled and let
through the click gate for that posting only, refused everywhere else."""

from __future__ import annotations

import json

import pytest

from jobhunt import autopilot_state, db
from jobhunt.apply_assist import job_answers, provenance, solve
from jobhunt.apply_assist import questions as qa
from jobhunt.apply_assist.schema import Resolution
from tests.test_autopilot_api import http  # noqa: F401  # the fixture
from tests.test_autopilot_questions import _park
from tests.test_click_invariant import EMPTY, RESUME, _prefs, click_pass, field

LABEL = "What is your top location preference?"
OPTIONS = ["Costa Mesa, CA", "Fort Collins, CO", "Washington, DC"]
BLOCKER = f"required field needs a human: {LABEL} (unrecognized field)"


def _answers(pid, value="Fort Collins, CO", label=LABEL, student=None):
    job = {qa.job_key(pid, label): value} if value else {}
    return provenance.lane_answers(dict(student or EMPTY), {}, job=job, posting_id=pid)


def _target():
    return field(LABEL, "select", OPTIONS)


def test_a_stored_job_answer_fills_its_own_posting_only(monkeypatch):
    _prefs(monkeypatch)
    _, passed = click_pass([_target()], _answers(7))
    assert [r.value for r in passed] == ["Fort Collins, CO"]
    # the same label on another posting: nothing stored for it, so it parks
    other = provenance.lane_answers(dict(EMPTY), {}, job=job_answers.get_for_posting(None, 8), posting_id=8)
    res, passed = click_pass([_target()], other)
    assert passed == [] and all(r.action == "ask" for r in res if r.field.label == LABEL)


def test_the_click_gate_refuses_one_postings_value_on_another(monkeypatch):
    _prefs(monkeypatch)
    mine = _answers(7)
    res = Resolution(_target(), qa.job_key(7, LABEL), "fill", value="Fort Collins, CO")
    assert provenance.source_of(res, mine, RESUME) == "stored"
    # posting 8's lane, even if it somehow carried posting 7's key and value
    stray = provenance.lane_answers(dict(EMPTY), {}, job={qa.job_key(7, LABEL): "Fort Collins, CO"}, posting_id=8)
    assert provenance.source_of(res, stray, RESUME) == ""
    # a changed value, a changed label, a value that is not an option, an agreement
    assert provenance.source_of(Resolution(_target(), res.semantic_key, "fill", value="Costa Mesa, CA"), mine, RESUME) == ""
    wrong = field("Which office do you prefer to join?", "select", OPTIONS)
    assert provenance.source_of(Resolution(wrong, res.semantic_key, "fill", value="Fort Collins, CO"), mine, RESUME) == ""
    not_option = Resolution(field(LABEL, "select", ["A", "B"]), res.semantic_key, "fill", value="Fort Collins, CO")
    assert provenance.source_of(not_option, mine, RESUME) == ""


def test_a_job_answer_does_not_fill_a_text_field_of_another_label(monkeypatch):
    other = field("Do you have any upcoming offer deadlines?", "text")
    assert solve._job_answer(other, _answers(7)) is None


@pytest.mark.parametrize("label", [
    "I consent to the storage of my data", "Why do you want to work here?",
    "Please describe your experience with a team", "Signature",
])
def test_consent_essay_and_signature_are_refused_even_per_job(label):
    assert qa.job_refusal(label)
    blocker = f"required field needs a human: {label} (unrecognized field)"
    assert qa.job_question_from_blocker(blocker) is None
    assert solve._job_answer(field(label, "text"), _answers(7, "Yes", label)) is None


def test_menu_values_must_be_the_forms_own_options():
    q = {"options": OPTIONS, "kind": "choice"}
    assert job_answers.check_value(q, "Costa Mesa, CA") == "Costa Mesa, CA"
    with pytest.raises(ValueError):
        job_answers.check_value(q, "Mars")
    with pytest.raises(ValueError):
        job_answers.check_value({"options": ["Yes, I agree to the terms", "No"], "kind": "choice"}, "Yes, I agree to the terms")


def _park_with_options(home, pid, blockers, options):
    _park(home, pid, "Acme", blockers)
    path = home / "data" / "autoapply" / "needs-you.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    rows[-1]["options"] = options
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))


def test_api_round_trip_stores_for_one_posting_and_requeues(http):
    home = autopilot_state._home()
    opts = {qa.norm_label(LABEL): OPTIONS}
    _park_with_options(home, 7, [BLOCKER], opts)
    _park_with_options(home, 8, [BLOCKER], opts)
    state = http.get("/api/autopilot").json()
    mine = [q for q in state["job_questions"] if q["posting_id"] == 7]
    assert mine and mine[0]["options"] == OPTIONS and mine[0]["kind"] == "choice"
    assert qa.custom_key(LABEL) not in {q["id"] for q in state["questions"]}  # still never global

    bad = http.post("/api/autopilot/answer-for-job", json={"posting_id": 7, "id": mine[0]["id"], "value": "Mars"})
    assert bad.status_code == 400 and "options" in bad.json()["error"]
    ok = http.post("/api/autopilot/answer-for-job",
                   json={"posting_id": 7, "id": mine[0]["id"], "value": "Fort Collins, CO"})
    assert ok.status_code == 200
    conn = db.connect(home / "data" / "jobhunt.db")
    assert job_answers.get_for_posting(conn, 7) == {qa.job_key(7, LABEL): "Fort Collins, CO"}
    assert job_answers.get_for_posting(conn, 8) == {}
    left = {(q["posting_id"]) for q in ok.json()["job_questions"]}
    assert left == {8}  # posting 8 still waits on its own answer
    assert 7 not in {n["posting_id"] for n in ok.json()["needs_you"]}  # re-queued
    blocked = json.loads((home / "data" / "autoapply" / "blocked.json").read_text())
    assert "7" not in blocked and "8" in blocked


def test_api_refuses_consent_and_unknown_questions(http):
    home = autopilot_state._home()
    consent = "required field needs a human: I consent to the storage of my data (unrecognized field)"
    _park(home, 7, "Acme", [consent, BLOCKER])
    got = http.get("/api/autopilot").json()["job_questions"]
    assert [q["label"] for q in got] == [LABEL]
    for qid in (qa.custom_key("I consent to the storage of my data"), "custom:not here", None):
        r = http.post("/api/autopilot/answer-for-job", json={"posting_id": 7, "id": qid, "value": "Yes"})
        assert r.status_code == 400
    r = http.post("/api/autopilot/answer-for-job", json={"posting_id": 9, "id": qa.custom_key(LABEL), "value": "x"})
    assert r.status_code == 400  # a posting that is not waiting on it


def test_the_run_records_the_forms_own_options_for_unanswered_list_questions():
    from types import SimpleNamespace

    from jobhunt.apply_assist.schema import Resolution as R

    digest = SimpleNamespace(residual=[R(_target(), None, "ask"), R(field("Notes", "text"), None, "ask")])
    assert job_answers.options_of(digest) == {qa.norm_label(LABEL): OPTIONS}
