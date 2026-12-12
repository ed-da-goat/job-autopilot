# ruff: noqa: F811
"""Review fixes on the per-job answer gate: a v0.1.9 database upgrades, first-person
certifications stay parked, short legal and test-score labels are answerable, and a per-job
answer fills a number or text box verbatim."""

from __future__ import annotations

import pytest

from jobhunt import db
from jobhunt.apply_assist import job_answers, provenance
from jobhunt.apply_assist import questions as qa
from tests.test_click_invariant import EMPTY, _prefs, click_pass, field

YN = ["Yes", "No"]


def _lane(pid, label, value, options=None):
    return provenance.lane_answers(
        dict(EMPTY), {}, job={qa.job_key(pid, label): value}, posting_id=pid,
        job_options={qa.job_key(pid, label): options} if options is not None else None,
    )


def _sent(label, answers, kind="select", options=YN):
    _, passed = click_pass([field(label, kind, options)], answers)
    return [(r.value, r.source) for r in passed if r.field.label == label]


def test_a_v09_database_upgrades_and_keeps_per_job_answers(tmp_path):
    path = tmp_path / "v09.db"
    conn = db.connect(path)
    job_answers.set_answer(conn, 7, "Do you hold a clearance?", "No", ["Yes", "No"])
    conn.execute("DROP TABLE job_answer_options")  # the v0.1.9 shape
    conn.execute("PRAGMA user_version=9")
    conn.commit()
    conn.close()
    assert db.SCHEMA_VERSION >= 10
    conn = db.connect(path)
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
        key = qa.job_key(7, "Do you hold a clearance?")
        assert job_answers.get_for_posting(conn, 7) == {key: "No"}
        job_answers.set_answer(conn, 7, "Do you hold a clearance?", "Yes", ["Yes", "No"])
        assert job_answers.get_options_for_posting(conn, 7) == {key: ["Yes", "No"]}
    finally:
        conn.close()


@pytest.mark.parametrize("label", [
    "By selecting Yes, I confirm that I am a U.S. person as defined by ITAR",
    "I verify that I am legally authorized to work in the U.S.",
    "I swear that the citizenship information I provided is true",
    "I represent that I will not require visa sponsorship",
    "I acknowledge that I am a U.S. citizen",
])
def test_first_person_certifications_stay_parked(monkeypatch, label):
    _prefs(monkeypatch)
    control = "Are you open to working in person in an office?"
    assert _sent(control, _lane(7, control, "Yes", YN)) == [("Yes", "stored")]
    assert qa.job_refusal(label)
    assert _sent(label, _lane(7, label, "Yes", YN)) == []


@pytest.mark.parametrize("label", [
    "Please confirm you can work onsite five days a week in our office",
    "Can you confirm you are legally authorized to work in the United States?",
])
def test_a_question_to_the_student_stays_answerable(monkeypatch, label):
    _prefs(monkeypatch)
    assert qa.job_refusal(label) == ""
    assert _sent(label, _lane(7, label, "Yes", YN)) == [("Yes", "stored")]


def test_a_short_citizenship_label_takes_the_students_own_pick(monkeypatch):
    _prefs(monkeypatch)
    label, opts = "Citizenship Status", ["U.S. Citizen", "Permanent Resident", "Other"]
    assert qa.job_refusal(label) == ""
    assert _sent(label, _lane(7, label, "U.S. Citizen", opts), options=opts) == [("U.S. Citizen", "stored")]
    assert _sent(label, _lane(7, label, "U.S. Citizen", opts), options=[*opts, "Foreign National"]) == []
    assert _sent(label, _lane(7, "Visa Status", "U.S. Citizen", opts), options=opts) == []


@pytest.mark.parametrize("kind", ["number", "text"])
@pytest.mark.parametrize("label", ["SAT Score", "ACT Composite Score"])
def test_a_per_job_answer_fills_a_test_score_box_verbatim(monkeypatch, kind, label):
    _prefs(monkeypatch)
    assert _sent(label, _lane(7, label, "1480"), kind=kind, options=[]) == [("1480", "stored")]
    assert _sent(label, _lane(7, "Other Score", "1480"), kind=kind, options=[]) == []


def test_the_api_offers_a_test_score_question():
    blocker = "required field needs a human: SAT Score (unrecognized field)"
    got = qa.job_question_from_blocker(blocker)
    assert got is not None and got["label"] == "SAT Score"
    assert qa.job_question_from_blocker("required field needs a human: Favorite color (unrecognized field)") is None
