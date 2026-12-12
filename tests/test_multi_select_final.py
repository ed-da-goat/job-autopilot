# ruff: noqa: F811
"""Final-pass fixes: a legal or test-score label is the student's own only in an allowlisted
form, an unreadable menu is never typed into, a disturbed field is asked before every path, and
the group heading a field sits under (an emergency-contact fieldset) refuses legal, test and
self-ID answers."""

from __future__ import annotations

import pytest

from jobhunt.apply_assist import fill, job_answers, provenance, solve, submit_guard
from jobhunt.apply_assist import questions as qa
from jobhunt.apply_assist.schema import FieldSpec, Resolution, TriageDigest
from tests.test_click_invariant import EMPTY, RESUME, _prefs
from tests.test_fill_browser import browser, fast_waits, page  # noqa: F401  # fixtures
from tests.test_multi_select import CITIES, FORM, _chips, _lane, _load, _spec

LEAKS = [
    "What is your son's citizenship?",
    "Citizenship of your daughter",
    "Household member citizenship",
    "Next of kin citizenship",
    "What is your roommate's country of citizenship?",
    "Co-signer citizenship status",
    "Citizenship status of the employee you are referring",
    "Spouse citizenship",
    "Do you know your son's citizenship?",
    "Mother's SAT score",
]
OWN = [
    "Citizenship", "Citizenship Status", "Country of citizenship", "Nationality (optional)",
    "SAT Score", "ACT Composite Score", "Your citizenship", "Your work authorization",
    "What is your citizenship?", "Are you a U.S. citizen?",
    "Do you now or will you in the future require visa sponsorship?",
    "Are you legally authorized to work in the United States?",
]


@pytest.mark.parametrize("label", LEAKS)
def test_a_legal_or_score_label_outside_the_allowed_forms_is_never_offered(label):
    assert qa.job_refusal(label)
    blocker = f"required field needs a human: {label} (unrecognized field)"
    assert qa.job_question_from_blocker(blocker) is None


@pytest.mark.parametrize("label", OWN)
def test_the_students_own_legal_forms_are_still_offered(label):
    assert qa.job_refusal(label) == ""


def test_a_group_heading_about_someone_else_refuses_even_a_bare_legal_label():
    assert qa.job_refusal("Citizenship") == ""
    for heading in ("Emergency contact", "Reference 1", "Dependent information", "Family", "Spouse",
                    "Parent or guardian", "Next of kin"):
        assert qa.job_refusal("Citizenship", heading), heading
    assert qa.job_refusal("Citizenship", "Work eligibility") == ""


def test_a_disturbed_field_is_asked_before_the_self_id_path():
    field = FieldSpec(selector="#g", kind="text", label="Gender", required=True, disturbed=True)
    [res] = solve.resolve([field], dict(EMPTY), RESUME, None, "Acme", autoapply=True)
    assert res.action == "ask" and res.value is None


def test_a_repeated_menu_text_parks_outright_and_nothing_is_typed_or_picked(page, fast_waits, monkeypatch):
    _prefs(monkeypatch)
    _load(page, city_options=["New York", "Remote", "New York"])
    spec = _spec(fill.scan_fields(page, autoapply=True), CITIES)
    assert spec.disturbed is True
    page.evaluate("window.__keys = []")
    res = Resolution(spec, qa.job_key(5, CITIES), "fill", value=job_answers.encode_multi(["New York"]))
    [outcome] = fill.apply_resolutions(page, [res], autoapply=True)
    assert outcome.committed is False and outcome.error
    assert page.evaluate("window.__keys") == [] and _chips(page) == []
    # and the same field resolves to a question, even with the student's list stored
    answers = _lane(CITIES, ["New York"], options=["New York", "Remote"])
    [mine] = [r for r in solve.resolve([spec], answers, RESUME, None, "Acme", autoapply=True)]
    assert mine.action == "ask"


_EMERGENCY = """
<fieldset id="ec"><legend>Emergency contact</legend>
  <label for="ec_cit">Citizenship</label><input id="ec_cit" name="ec_cit" required>
  <label for="ec_gender">Gender</label><input id="ec_gender" name="ec_gender" required>
</fieldset>
<h3>Dependent information</h3>
<label for="dep_nat">Nationality</label><input id="dep_nat" name="dep_nat" required>
<h3>Work eligibility</h3>
<label for="own_cit">Citizenship</label><input id="own_cit" name="own_cit" required>
"""


def test_a_citizenship_field_in_an_emergency_contact_fieldset_is_refused(page, fast_waits, monkeypatch):
    _prefs(monkeypatch)
    submit_guard.install(page)
    page.set_content(FORM.read_text())
    page.evaluate("(html) => document.querySelector('form').insertAdjacentHTML('beforeend', html)", _EMERGENCY)
    fields = fill.scan_fields(page, autoapply=True)
    by_id = {f.elem_id: f for f in fields}
    assert by_id["ec_cit"].section == "Emergency contact"
    assert by_id["dep_nat"].section == "Dependent information"
    assert by_id["own_cit"].section == "Work eligibility"
    # the student's own per-job answers for these exact labels: only his own group is filled
    for fid, label in (("ec_cit", "Citizenship"), ("dep_nat", "Nationality"), ("own_cit", "Citizenship")):
        answers = _lane(label, "United States")
        [res] = [r for r in solve.resolve([by_id[fid]], answers, RESUME, None, "Acme", autoapply=True)]
        res = provenance.annotate([res], answers, RESUME)[0]
        assert (res.action, res.source) == (("fill", "stored") if fid == "own_cit" else ("ask", "")), fid
    [gender] = solve.resolve([by_id["ec_gender"]], dict(EMPTY), RESUME, None, "Acme", autoapply=True)
    assert gender.action == "ask"


def test_the_group_heading_reaches_the_question_list_and_a_refused_group_is_dropped():
    own = FieldSpec(selector="#a", kind="text", label="Do you hold a security clearance?", section="Work eligibility")
    digest = TriageDigest(5, "u", "greenhouse", [], [Resolution(own, None, "ask")], [], [])
    assert job_answers.sections_of(digest) == {qa.norm_label(own.label): "Work eligibility"}
    item = {"blockers": ["required field needs a human: Are you a U.S. citizen? (unrecognized field)"],
            "sections": {qa.norm_label("Are you a U.S. citizen?"): "Emergency contact"}}
    assert qa.job_questions_of(item) == []
    item["sections"] = {qa.norm_label("Are you a U.S. citizen?"): "Work eligibility"}
    [q] = qa.job_questions_of(item)
    assert q["section"] == "Work eligibility"
