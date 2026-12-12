"""Real questions that are plainly about the student are answerable from his own per-job pick:
a question about him with role, place, company or time context, led by statements about the
role, the company or the law; a statement-only label only when the field has options. Every
refusal the reviewers proved (other people, joint "you or X", certifications, headings) holds."""

from __future__ import annotations

import pytest

from jobhunt.apply_assist import provenance
from jobhunt.apply_assist import questions as qa
from jobhunt.apply_assist.schema import FieldSpec
from tests.test_click_invariant import EMPTY, _prefs, click_pass

YN = ["Yes", "No"]
QUESTIONS = [
    "Are you willing to work in-person for 12 weeks during the internship?",
    "Are you authorized to work in the stated location of this role?",
    "Are you legally eligible to work in the United States for Formlabs?",
    "This role requires working full-time on-site at our El Segundo, CA office. "
    "Are you willing and able to work on-site?",
    "At Astranis, we value in-person collaboration and a strong work ethic. "
    "Are you comfortable with working onsite at our San Francisco HQ 5 days a week?",
    "Astranis complies with U.S. Government space technology export regulations, therefore "
    "will you state which of the following applies to you:",
]
STATEMENT = (
    "EXPORT CONTROLS - This position requires access to information and technology that is "
    "subject to U.S. export controls. Your responses to the questions below will be used solely "
    "to determine your eligibility under U.S. law to receive information and materials subject "
    "to U.S. export controls."
)
EXPORT_OPTIONS = ["U.S. citizen or permanent resident", "None of the above"]


def _sent(label, value, options, kind="select", menu=False):
    pid = 7
    answers = provenance.lane_answers(
        dict(EMPTY), {}, job={qa.job_key(pid, label): value}, posting_id=pid,
        job_options={qa.job_key(pid, label): options} if options else None,
    )
    field = FieldSpec(selector="#q", kind=kind, label=label, required=True,
                      options=[] if menu else list(options), menu_options=list(options) if menu else [])
    _, passed = click_pass([field], answers)
    return [(r.value, r.source) for r in passed]


@pytest.mark.parametrize("label", QUESTIONS)
def test_a_real_question_about_the_student_is_answerable_from_his_own_pick(monkeypatch, label):
    _prefs(monkeypatch)
    assert qa.job_refusal(label) == ""
    assert _sent(label, "Yes", YN) == [("Yes", "stored")]
    assert _sent(label, "Yes", YN, kind="text", menu=True) == [("Yes", "stored")]


def test_a_statement_only_label_is_answerable_only_from_a_captured_option(monkeypatch):
    _prefs(monkeypatch)
    pick = EXPORT_OPTIONS[0]
    assert qa.job_refusal(STATEMENT) != ""
    assert qa.job_refusal(STATEMENT, has_options=True) == ""
    assert _sent(STATEMENT, pick, EXPORT_OPTIONS, kind="text", menu=True) == [(pick, "stored")]
    assert _sent(STATEMENT, pick, EXPORT_OPTIONS) == [(pick, "stored")]
    # free text, or a pick that is not exactly one option, stays with the student
    assert _sent(STATEMENT, "I am a U.S. person", [], kind="text") == []
    assert _sent(STATEMENT, "U.S. citizen", EXPORT_OPTIONS, kind="text", menu=True) == []
    item = {"blockers": [f"required field needs a human: {STATEMENT} (unrecognized field)"],
            "options": {qa.norm_label(STATEMENT): EXPORT_OPTIONS}}
    [q] = qa.job_questions_of(item)
    assert q["options"] == EXPORT_OPTIONS
    assert qa.job_questions_of({**item, "options": {}}) == []


@pytest.mark.parametrize("label", [
    "Will you or a dependent require visa sponsorship?",
    "Do you or anyone in the household require sponsorship?",
    "What is your son's citizenship?",
    "Citizenship of your daughter",
    "Spouse citizenship",
    "By selecting Yes, I confirm that I am a U.S. person as defined by ITAR",
    "I verify that I am legally authorized to work in the U.S.",
    "I swear that the citizenship information I provided is true",
    "Sponsor name",
    "This role requires export access. Is your spouse a U.S. citizen?",
    "This role requires export access. Will you or your spouse need a visa?",
    "This role requires export access. Do you know the citizenship of John Smith?",
])
def test_every_reviewed_refusal_still_holds_even_with_options(label):
    assert qa.job_refusal(label)
    assert qa.job_refusal(label, has_options=True)


def test_a_heading_about_someone_else_still_refuses_a_real_question():
    for label in (*QUESTIONS, "Citizenship"):
        assert qa.job_refusal(label, "Emergency Contact", True)
