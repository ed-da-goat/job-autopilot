# ruff: noqa: F811
"""How a field's group headings are read: the whole chain of enclosing headings (a nested
fieldset inside "Emergency Contact"), a heading equal to the label dropped, the Ashby widgets
scanned the same way (and refused when no heading is found), heading words matched as whole
words, and joint questions ("you or a dependent") never taken as the student's own."""

from __future__ import annotations

import pytest

from jobhunt.apply_assist import fill, job_answers, provenance, solve, submit_guard
from jobhunt.apply_assist import questions as qa
from jobhunt.apply_assist.schema import FieldSpec, Resolution, TriageDigest
from tests.test_click_invariant import RESUME, _prefs
from tests.test_fill_browser import browser, fast_waits, page  # noqa: F401  # fixtures
from tests.test_multi_select import FORM, _lane

_NESTED = """
<fieldset><legend>Emergency Contact</legend>
  <fieldset><legend>Address</legend>
    <label for="n_cit">Citizenship</label><input id="n_cit" name="n_cit" required>
  </fieldset>
</fieldset>
<h3>Emergency Contact</h3>
<fieldset><legend>Citizenship</legend>
  <label for="own_cit">Citizenship</label><input id="own_cit" name="own_cit" required>
</fieldset>
<h3>Work eligibility</h3>
<h4>Legal</h4>
<label for="elig">Citizenship</label><input id="elig" name="elig" required>
"""


def _resolve(field, label, value="United States"):
    answers = _lane(label, value)
    [res] = solve.resolve([field], answers, RESUME, None, "Acme", autoapply=True)
    return provenance.annotate([res], answers, RESUME)[0]


def test_the_whole_chain_of_headings_is_recorded_and_checked(page, fast_waits, monkeypatch):
    _prefs(monkeypatch)
    submit_guard.install(page)
    page.set_content(FORM.read_text())
    page.evaluate("(html) => document.querySelector('form').insertAdjacentHTML('beforeend', html)", _NESTED)
    by_id = {f.elem_id: f for f in fill.scan_fields(page, autoapply=True)}
    # innermost first; the nearest legend is not the only heading that counts
    assert by_id["n_cit"].sections[:2] == ["Address", "Emergency Contact"]
    assert _resolve(by_id["n_cit"], "Citizenship").action == "ask"
    # a fieldset that is the question itself reports no heading of its own label's
    assert "Citizenship" not in by_id["own_cit"].sections
    assert by_id["own_cit"].sections[0] == "Emergency Contact"
    assert _resolve(by_id["own_cit"], "Citizenship").action == "ask"
    # headings nest by level: h4 "Legal" under h3 "Work eligibility" under the form's own
    assert by_id["elig"].sections[:2] == ["Legal", "Work eligibility"]
    res = _resolve(by_id["elig"], "Citizenship")
    assert (res.action, res.source) == ("fill", "stored")


_ASHBY = """
<div class="ashby-application-form-container">
  __HEAD__
  <div class="ashby-application-form-field-entry">
    <label class="ashby-application-form-question-title">Are you legally authorized to work in the United States?</label>
    <div class="ashby-application-form-input-yesno"><button type="button">Yes</button><button type="button">No</button></div>
  </div>
</div>
"""
_ASHBY_LABEL = "Are you legally authorized to work in the United States?"


def _ashby(page, head):
    page.set_content("<!doctype html><html><body><form>" + _ASHBY.replace("__HEAD__", head) + "</form></body></html>")
    [spec] = fill.scan_fields(page, autoapply=True)
    return spec


def test_an_ashby_widget_gets_the_same_chain(page, monkeypatch):
    _prefs(monkeypatch)
    spec = _ashby(page, "<h3>Emergency contact</h3>")
    assert spec.sections == ["Emergency contact"] and spec.section_unknown is False
    assert _resolve(spec, _ASHBY_LABEL, "Yes").action == "ask"
    spec = _ashby(page, "<h3>Work eligibility</h3>")
    res = _resolve(spec, _ASHBY_LABEL, "Yes")
    assert (res.action, res.value) == ("fill", "Yes")


def test_an_ashby_widget_under_no_heading_keeps_legal_answers_with_the_student(page, monkeypatch):
    _prefs(monkeypatch)
    spec = _ashby(page, "")
    assert spec.sections == [] and spec.section_unknown is True
    assert _resolve(spec, _ASHBY_LABEL, "Yes").action == "ask"


@pytest.mark.parametrize("heading", ["Work Preferences", "Relatively quick questions", "Visa sponsorship", "Contact us"])
def test_a_heading_is_matched_by_whole_words(heading):
    assert not qa.section_is_other_person(heading)
    assert qa.job_refusal("Citizenship", heading) == ""


@pytest.mark.parametrize("heading", [
    "Contact person", "Roommate", "Guardian", "Beneficiary", "Co-signer", "Cosigner", "Household",
    "Next of kin", "Dependents", "Children", "Son", "Daughter", "Siblings", "Partner", "Spouse",
    "Parents", "Relatives", "Referrer", "Referee", "References", "Reference", "Emergency",
])
def test_the_other_person_heading_words(heading):
    assert qa.section_is_other_person(heading)
    assert qa.job_refusal("Citizenship", heading)


@pytest.mark.parametrize("label", [
    "Will you or a dependent require visa sponsorship?",
    "Do you or anyone in the household require sponsorship?",
    "Are you and your spouse U.S. citizens?",
    "Do you or any member of your family need sponsorship?",
    "Do you/your spouse require visa sponsorship?",
])
def test_a_question_that_pairs_you_with_anyone_else_is_never_the_students_own(label):
    assert qa.job_refusal(label)


def test_the_students_own_question_is_still_offered():
    assert qa.job_refusal("Will you now or in the future require visa sponsorship?") == ""


def test_every_heading_in_the_chain_decides_and_the_outermost_is_shown():
    own = FieldSpec(selector="#a", kind="text", label="Are you a U.S. citizen?",
                    sections=["Address", "Work eligibility"], section="Address")
    digest = TriageDigest(5, "u", "greenhouse", [], [Resolution(own, None, "ask")], [], [])
    norm = qa.norm_label(own.label)
    assert job_answers.sections_of(digest) == {norm: "Work eligibility > Address"}
    chains = job_answers.section_chains_of(digest)
    assert chains == {norm: ["Address", "Work eligibility"]}
    blocker = "required field needs a human: Are you a U.S. citizen? (unrecognized field)"
    item = {"blockers": [blocker], "sections": {norm: "Address"}, "section_chains": {norm: ["Address", "Emergency Contact"]}}
    assert qa.job_questions_of(item) == []
    item["section_chains"] = {norm: ["Address", "Work eligibility"]}
    [q] = qa.job_questions_of(item)
    assert q["section"] == "Address"


@pytest.mark.parametrize("heading", [
    "Husband's details", "Wife", "Mother / Father", "Stepmother", "Fiancé information", "Fiancée",
    "Fiance", "Caregiver", "Grandparent", "Grandmother", "Uncle", "Aunt", "Cousin", "In-law",
    "Stepparent", "Guardian",
    "Contacto de emergencia", "Emergencia", "Cónyuge", "Padre", "Madre", "Familiar",
    "Notfallkontakt", "Ehepartner", "Eltern",
    "Contact d'urgence", "En cas d'urgence", "Conjoint", "Parent",
])
def test_more_family_and_other_language_headings_refuse_legal_answers(heading):
    assert qa.section_is_other_person(heading)
    assert qa.job_refusal("Citizenship", heading)
    field = FieldSpec(selector="#g", kind="text", label="Gender", required=True, sections=[heading], section=heading)
    [res] = solve.resolve([field], {"gender": "Male"}, None, None, "Acme", autoapply=True)
    assert res.action == "ask" and res.value is None


@pytest.mark.parametrize("heading", ["Your contact information", "Work Preferences", "Contact us", "Padrón"])
def test_ordinary_headings_still_leave_the_answer_to_the_student(heading):
    assert not qa.section_is_other_person(heading)
    assert qa.job_refusal("Citizenship", heading) == ""
