# ruff: noqa: F811
"""A student's own answer for ONE posting clears the legal questions (sponsorship, work
authorization, on site, citizenship, export control) when, and only when, it is that posting's
row for that exact label, one exact current option (or the typed text verbatim), and the
options still match the ones the student saw. Rule and derived answers stay refused."""

from __future__ import annotations

import json

import pytest

from jobhunt import autopilot_state, db
from jobhunt.apply_assist import job_answers, provenance
from jobhunt.apply_assist import questions as qa
from jobhunt.apply_assist.keys import classify
from jobhunt.apply_assist.schema import FieldSpec, Resolution
from tests.test_autopilot_api import http  # noqa: F401  # the fixture
from tests.test_autopilot_questions import _park
from tests.test_click_invariant import EMPTY, RESUME, _prefs, click_pass, field

YN = ["Yes", "No"]
EXPORT = "Are you a U.S. citizen, permanent resident or protected individual under export control regulations?"
SPONSOR = "Will you now or in the future require visa sponsorship to work in the United States?"
ONSITE = "Are you open to working in person in an office?"
LEGAL = [(EXPORT, "Yes"), (SPONSOR, "No"), (ONSITE, "Yes")]


def _lane(pid, label, value, options=None, student=None):
    job = {qa.job_key(pid, label): value} if value else {}
    opts = {qa.job_key(pid, label): options} if options is not None else None
    return provenance.lane_answers(dict(student or EMPTY), {}, job=job, posting_id=pid, job_options=opts)


def _sent(label, answers, options=YN, kind="select"):
    _, passed = click_pass([field(label, kind, options)], answers)
    return [(r.value, r.source) for r in passed if r.field.label == label]


@pytest.mark.parametrize(("label", "value"), LEGAL)
def test_a_per_job_answer_clears_each_legal_question(monkeypatch, label, value):
    _prefs(monkeypatch)
    assert _sent(label, _lane(7, label, value, YN)) == [(value, "stored")]
    # the same question with no answer, another posting's answer, or another label's: parked
    assert _sent(label, _lane(7, label, "")) == []
    elsewhere = provenance.lane_answers(dict(EMPTY), {}, job={qa.job_key(8, label): value}, posting_id=8)
    asked_on_7 = provenance.lane_answers(dict(EMPTY), {}, job={qa.job_key(7, label): value}, posting_id=8)
    assert _sent(label, elsewhere) == [(value, "stored")] and _sent(label, asked_on_7) == []
    other = "Do you need us to sponsor a visa for you at any point?" if label != SPONSOR else EXPORT
    assert _sent(label, _lane(7, other, value, YN)) == []


@pytest.mark.parametrize(("label", "value"), LEGAL)
def test_a_changed_option_set_or_a_value_without_an_exact_option_parks(monkeypatch, label, value):
    _prefs(monkeypatch)
    assert _sent(label, _lane(7, label, value, YN)) == [(value, "stored")]
    assert _sent(label, _lane(7, label, value, YN), options=[*YN, "Prefer not to say"]) == []
    assert _sent(label, _lane(7, label, value, ["Yes", "No", "Maybe"])) == []
    # nothing recorded when he answered: the exact option alone decides
    assert _sent(label, _lane(7, label, value, []), options=[*YN, "Prefer not to say"]) == [(value, "stored")]
    assert _sent(label, _lane(7, label, "Yes, I am", YN)) == []
    # case and spacing only
    assert _sent(label, _lane(7, label, value.lower(), YN)) == [(value, "stored")]


def test_a_free_text_legal_answer_is_sent_verbatim(monkeypatch):
    _prefs(monkeypatch)
    assert _sent(SPONSOR, _lane(7, SPONSOR, "No sponsorship needed"), options=[], kind="text") == [
        ("No sponsorship needed", "stored")]
    res = Resolution(field(SPONSOR, "text"), qa.job_key(7, SPONSOR), "fill", value="no sponsorship needed")
    assert provenance.source_of(res, _lane(7, SPONSOR, "No sponsorship needed"), RESUME) == ""


@pytest.mark.parametrize("label", [
    "I certify that I am a U.S. citizen", "I agree to the export control terms",
    "Electronic signature: type your name to confirm citizenship", "I consent to a background check",
])
def test_an_attestation_stays_parked_even_with_a_per_job_answer(monkeypatch, label):
    _prefs(monkeypatch)
    assert _sent(SPONSOR, _lane(7, SPONSOR, "No", YN)) == [("No", "stored")]  # the control
    assert _sent(label, _lane(7, label, "Yes", YN)) == []
    assert _sent(label, _lane(7, label, "Yes", ["Yes", "No"])) == []


def test_a_rule_answer_to_a_legal_question_is_still_refused(monkeypatch):
    _prefs(monkeypatch)
    assert _sent(SPONSOR, _lane(7, SPONSOR, "No", YN)) == [("No", "stored")]
    ruled = provenance.lane_answers({**EMPTY, "sponsorship": "No"}, {}, job={qa.job_key(7, "Other?"): "x"}, posting_id=7)
    assert _sent("Do you require sponsorship, now or later?", ruled) == []
    assert _sent(EXPORT, provenance.lane_answers({**EMPTY, "citizenship": "US"}, {}, job={qa.job_key(7, "Other?"): "x"}, posting_id=7)) == []


def test_a_menu_that_committed_another_option_blocks_the_click():
    from types import SimpleNamespace

    mine = SimpleNamespace(semantic_key=qa.job_key(7, SPONSOR), picked="No", value="no")
    other = SimpleNamespace(semantic_key=qa.job_key(7, SPONSOR), picked="No, but ask later", value="No")
    rule = SimpleNamespace(semantic_key="sponsorship", picked="No, thanks", value="No")
    assert not provenance.picked_differs(mine)
    assert provenance.picked_differs(other)
    assert not provenance.picked_differs(rule)


def test_a_duration_question_is_not_onsite_ok():
    label = "Preferred Internship/Co-Op Duration: Confirm the number of consecutive weeks you are able to work in-person on site"
    weeks = ["12", "13", "14", "15", "16", "17+"]
    assert classify(FieldSpec(selector="#d", kind="select", label=label, options=weeks), "Rocket Lab") is None
    still = FieldSpec(selector="#o", kind="select", label=ONSITE, options=YN)
    assert classify(still, "Rocket Lab") == "onsite_ok"


def _park_with_options(home, pid, blockers, options):
    _park(home, pid, "Anduril", blockers)
    path = home / "data" / "autoapply" / "needs-you.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    rows[-1]["options"] = options
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))


@pytest.mark.parametrize(("label", "value", "reason"), [
    (SPONSOR, "No", "held back: not a question this tool recognizes as yours"),
    (ONSITE, "Yes", "held back: not a question this tool recognizes as yours"),
    (EXPORT, "Yes", "held back: not a question this tool recognizes as yours"),
    (SPONSOR, "No", "no answer from you stands behind it"),
])
def test_the_stored_answer_takes_effect_from_api_to_send(http, monkeypatch, label, value, reason):
    _prefs(monkeypatch)
    home = autopilot_state._home()
    blocker = f"required field needs a human: {label} ({reason})"
    _park_with_options(home, 7, [blocker], {qa.norm_label(label): YN})
    asked = [q for q in http.get("/api/autopilot").json()["job_questions"] if q["posting_id"] == 7]
    assert [q["label"] for q in asked] == [label] and asked[0]["options"] == YN
    ok = http.post("/api/autopilot/answer-for-job", json={"posting_id": 7, "id": asked[0]["id"], "value": value})
    assert ok.status_code == 200
    conn = db.connect(home / "data" / "jobhunt.db")
    key = qa.job_key(7, label)
    assert job_answers.get_for_posting(conn, 7) == {key: value}
    assert job_answers.get_options_for_posting(conn, 7) == {key: YN}
    answers = provenance.lane_answers(
        dict(EMPTY), {}, job=job_answers.get_for_posting(conn, 7), posting_id=7,
        job_options=job_answers.get_options_for_posting(conn, 7),
    )
    assert _sent(label, answers) == [(value, "stored")]
    # the form later offers a different menu
    assert _sent(label, answers, options=[*YN, "Decline"]) == []
    # and another posting never sees it
    assert job_answers.get_for_posting(conn, 8) == {}


def test_the_api_still_refuses_an_attestation(http):
    home = autopilot_state._home()
    label = "I certify that I am a U.S. citizen"
    _park(home, 7, "Anduril", [f"required field needs a human: {label} (held back: not a question this tool recognizes as yours)"])
    assert http.get("/api/autopilot").json()["job_questions"] == []
    r = http.post("/api/autopilot/answer-for-job", json={"posting_id": 7, "id": qa.custom_key(label), "value": "Yes"})
    assert r.status_code == 400
