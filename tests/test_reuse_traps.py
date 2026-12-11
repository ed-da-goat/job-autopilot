"""Adversarial reuse of a stored custom answer: a wrong reuse is a false submit, so each trap parks.

A stored answer belongs to one whole question. These cases put a near neighbour in front of it
(same first words, a negation, a consent-shaped option, an option that is not the answer) and
expect the engine to ask. The duplicate guard at the end: answering a question never reopens a
posting that was already clicked."""

from __future__ import annotations

import json

import pytest

from jobhunt import autoapply
from jobhunt.apply_assist import questions as qa, solve
from jobhunt.apply_assist.schema import FieldSpec

US = "Have you previously worked for this company or any of its subsidiaries in the United States"
CANADA = "Have you previously worked for this company or any of its subsidiaries in Canada"


def _actions(fields, answers):
    return [(r.action, r.value) for r in solve.resolve(fields, answers, None, autoapply=True)]


def _text(label):
    return FieldSpec(selector="#q", kind="text", label=label + " *", required=True)


def _pick(label, options, kind="radio"):
    return FieldSpec(selector="#q", kind=kind, label=label + " *", options=options, required=True)


def test_trap_a_labels_sharing_sixty_characters_are_two_questions():
    assert US[:60] == CANADA[:60]
    assert qa.custom_key(US) != qa.custom_key(CANADA)
    assert len(qa.custom_key(US)) <= 80
    answers = {qa.custom_key(US): "No"}
    assert _actions([_text(CANADA)], answers) == [("ask", None)]
    assert _actions([_pick(CANADA, ["Yes", "No"])], answers) == [("ask", None)]
    assert _actions([_text(US)], answers) == [("fill", "No")]  # the same question still reuses


def test_trap_a_long_label_keeps_one_key_whatever_the_noise():
    assert qa.custom_key(US + "?") == qa.custom_key("  " + US.upper() + " (required)")


@pytest.mark.parametrize(
    "asked",
    [
        "Do you NOT require an employer letter of support for your work permit",
        "Will you be able to work without an employer letter of support for your work permit",
        "Do you require an employer letter of support for your work permit or will you work without one",
    ],
)
def test_trap_b_negated_or_reworded_question_parks(asked):
    answers = {qa.custom_key("Do you require an employer letter of support for your work permit"): "No"}
    assert _actions([_text(asked)], answers) == [("ask", None)]
    assert _actions([_pick(asked, ["Yes", "No"])], answers) == [("ask", None)]


@pytest.mark.parametrize("asked", ["Do you NOT require sponsorship", "Will you be able to work without sponsorship"])
def test_trap_b_negated_sponsorship_never_takes_the_stored_no(asked):
    res = solve.resolve([_pick(asked, ["Yes", "No"])], {"sponsorship": "No"}, None, autoapply=True)
    assert res[0].action != "fill"


def test_trap_c_a_stored_yes_never_picks_a_consent_option():
    label = "Are you comfortable with the arbitration process"
    answers = {qa.custom_key(label): "Yes"}
    consent = ["Yes, I agree to binding arbitration", "No"]
    assert _actions([_pick(label, consent)], answers) == [("ask", None)]
    assert _actions([_pick(label, ["Yes, I certify this is true", "Yes, I consent", "No"], "select")], answers) == [("ask", None)]
    assert _actions([_pick(label, ["Yes", "Yes, I agree to binding arbitration", "No"])], answers) == [("fill", "Yes")]


def test_trap_d_an_option_that_is_not_the_stored_answer_parks():
    label = "Are you comfortable commuting to the downtown office"
    answers = {qa.custom_key(label): "Yes"}
    for options in (
        ["Yes, I am able to relocate", "No"],
        ["Yes, with a stipend", "Yes, without a stipend", "No"],
        ["Maybe", "No"],
        ["Sometimes", "Rarely"],
    ):
        assert _actions([_pick(label, options)], answers) == [("ask", None)], options
    # The same words after "Yes," settle it; so does the exact word.
    assert _actions([_pick(label, ["Yes", "No"])], answers) == [("fill", "Yes")]
    assert _actions([_pick(label, ["Yes, hybrid", "No"])], {qa.custom_key(label): "hybrid"}) == [("fill", "Yes, hybrid")]


def test_a_label_cut_short_by_the_gate_is_never_stored():
    live = "Do you currently hold an active security clearance with the US government or any allied government today " + "x" * 30
    clipped = live[:117] + "..."
    item = {"blockers": [f"required field needs a human: {clipped} (unrecognized field)"]}
    assert qa.questions_of(item) == []


# --- duplicate guard ---------------------------------------------------------------------------


def _root_with_blocked(tmp_path, pid):
    root = tmp_path / "autoapply"
    root.mkdir()
    (root / "blocked.json").write_text(json.dumps({str(pid): {"reason": "x", "at": "2026-12-01T00:00:00+00:00"}}))
    return root


@pytest.mark.parametrize("status", ["submitted", "unconfirmed", "handed_off"])
def test_answering_never_requeues_a_clicked_posting(tmp_path, status):
    root = _root_with_blocked(tmp_path, 7)
    (root / "outcomes.jsonl").write_text(json.dumps({"posting_id": 7, "status": status}) + "\n")
    assert autoapply.requeue_blocked(root, [7], settled=[7]) == []
    assert "7" in autoapply.load_blocked(root)
    assert not (root / "needs-you.jsonl").exists()


def test_answering_never_requeues_a_posting_with_a_click_marker(tmp_path):
    root = _root_with_blocked(tmp_path, 8)
    (root / "submitted").mkdir()
    (root / "submitted" / "8.json").write_text(json.dumps({"status": "unconfirmed"}))
    assert autoapply.requeue_blocked(root, [8], settled=[8]) == []
    assert "8" in autoapply.load_blocked(root)


def test_answering_requeues_a_posting_that_only_parked(tmp_path):
    root = _root_with_blocked(tmp_path, 9)
    (root / "outcomes.jsonl").write_text(json.dumps({"posting_id": 9, "status": "blocked"}) + "\n")
    assert autoapply.requeue_blocked(root, [9], settled=[9]) == [9]


POSTING_SPECIFIC = [
    'Do you meet all the essential qualifications that are listed under the "You\'ll Bring These Qualifications" section?',
    "What is your top location preference?",
    "Have you previously interviewed at Rocket Lab?",
    "Do you meet the minimum qualifications listed above?",
    "Can you perform the duties described in this job posting?",
    "Which locations are you interested in?",
    "Preferred office",
    "Which team would you like to join?",
    "Do you meet the requirements listed below?",
    "This position requires a security clearance. Do you have one?",
]
REUSABLE = [
    "What country do you live in?",
    "How did you hear about us?",
    "Are you willing to relocate?",
    "Are you open to working in person or onsite?",
    "Are you over 18 years of age?",
    "What is your earliest start date?",
    "What is your graduation date?",
    "What is your end date month and year?",
    "Are you legally authorized to work in this country?",
    "Will you now or in the future require sponsorship?",
    "What are your salary expectations?",
    "What is your notice period?",
    "What is your postal code?",
    "What is your street address?",
    "What is your GPA?",
    "What degree are you pursuing?",
]


@pytest.mark.parametrize("label", POSTING_SPECIFIC)
def test_posting_specific_labels_are_refused_for_reuse(label):
    assert qa.is_company_dependent(label)
    assert qa.storable_question(f"required question is unanswered: {label}") is None


@pytest.mark.parametrize("label", REUSABLE)
def test_reusable_labels_stay_accepted(label):
    assert not qa.is_company_dependent(label)


def test_stored_answer_for_essential_qualifications_parks_instead_of_filling():
    label = POSTING_SPECIFIC[0]
    answers = {qa.custom_key(label): "Yes"}
    assert _actions([_pick(label, ["Yes", "No"])], answers) == [("ask", None)]
    assert _actions([_text(POSTING_SPECIFIC[1])], {qa.custom_key(POSTING_SPECIFIC[1]): "Atlanta"}) == [("ask", None)]
