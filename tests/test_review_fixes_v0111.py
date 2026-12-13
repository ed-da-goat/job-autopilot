"""Review fixes for v0.1.11: typed-out consent in essays, one label twice on a form, the cover
letter only into its own field, essays read back exactly, one-line letter values, bank warnings."""

from __future__ import annotations


import pytest

from jobhunt import answer_bank
from jobhunt.apply_assist import cover_template, provenance, submit
from jobhunt.apply_assist import questions as qa
from jobhunt.apply_assist.schema import FieldSpec, FillOutcome, TriageDigest
from tests.test_click_invariant import EMPTY, _prefs, click_pass

WHY = "Why are you interested in working for Ursa Major?"
ESSAY = "I built a robot arm in my dorm.\n\nIt taught me to ship small and test early."


def _box(label, n=0, **kw):
    return FieldSpec(selector=f"#t{n}", kind="textarea", label=label, required=True, **kw)


def _lane(pid, pairs):
    job = {qa.job_key(pid, label): value for label, value in pairs}
    return provenance.lane_answers(dict(EMPTY), {}, job=job, posting_id=pid)


# --- 1. typed-out consent -----------------------------------------------------------------

TYPED = [
    "E-Sign: type your full name",
    "Type your initials to confirm the information above is accurate",
    "Type YES if you have read and understood the policy above",
    "Please type your name to confirm you have read the code of conduct",
    "Type 'YES' to opt in to text messages",
]


@pytest.mark.parametrize("label", TYPED)
@pytest.mark.parametrize("value", ["Jane Doe", "YES", "J.D.", "I agree"])
def test_a_typed_out_consent_is_never_an_essay_answer(monkeypatch, label, value):
    _prefs(monkeypatch)
    assert qa.job_refusal(label, essay=True)
    _, passed = click_pass([_box(label)], _lane(7, [(label, value)]))
    assert passed == []


@pytest.mark.parametrize(
    "label",
    [WHY, "Describe a project you are proud of", "Please describe your goals", "Tell us about yourself",
     "In 100 words, what drew you here", "Briefly explain your interest", "If yes, please explain.",
     "Share an example of teamwork", "How did you hear about us?", "Anything else we should know?"],
)
def test_a_prompt_label_still_takes_the_students_essay(monkeypatch, label):
    _prefs(monkeypatch)
    _, passed = click_pass([_box(label)], _lane(7, [(label, ESSAY)]))
    assert [r.value for r in passed] == [ESSAY]


def test_a_short_essay_value_that_agrees_is_refused(monkeypatch):
    _prefs(monkeypatch)
    for value in ("I agree", "Yes, I accept", "Accept"):
        _, passed = click_pass([_box(WHY)], _lane(7, [(WHY, value)]))
        assert passed == []


# --- 2. the same label twice --------------------------------------------------------------

EXPLAIN = "If yes, please explain."


def _twice(sections=True):
    fields = [
        FieldSpec(selector="#a", kind="radio", label="Ever been terminated?", options=["Yes", "No"]),
        _box(EXPLAIN, 1),
        FieldSpec(selector="#b", kind="radio", label="Relatives at Acme?", options=["Yes", "No"]),
        _box(EXPLAIN, 2),
    ]
    return qa.assign_contexts(fields)


def test_two_identical_labels_get_their_own_context_and_answers(monkeypatch):
    _prefs(monkeypatch)
    fields = _twice()
    one, two = fields[1], fields[3]
    assert one.context != two.context and "terminated" in one.context and "Relatives" in two.context
    pairs = [(qa.job_label(EXPLAIN, one.context), "I left a role after a layoff in 2023."),
             (qa.job_label(EXPLAIN, two.context), "None that I know of at this company.")]
    _, passed = click_pass(fields[1:2] + fields[3:4], _lane(7, pairs))
    assert sorted(r.value for r in passed) == sorted(v for _, v in pairs)
    by_selector = {r.field.selector: r.value for r in passed}
    assert by_selector["#t1"] == pairs[0][1] and by_selector["#t2"] == pairs[1][1]


def test_one_answer_under_the_plain_label_is_not_sent_to_either_box(monkeypatch):
    _prefs(monkeypatch)
    fields = _twice()
    _, passed = click_pass(fields[1:2] + fields[3:4], _lane(7, [(EXPLAIN, "I left after a layoff.")]))
    assert passed == []


def test_a_duplicate_with_no_context_parks(monkeypatch):
    _prefs(monkeypatch)
    fields = qa.assign_contexts([_box(EXPLAIN, 1), _box(EXPLAIN, 2)])
    assert all(f.dup_label and not f.context for f in fields)
    _, passed = click_pass(fields, _lane(7, [(EXPLAIN, "I left after a layoff.")]))
    assert passed == []


def test_needs_you_names_each_duplicate_apart():
    fields = _twice()
    names = [submit._field_name(f) for f in (fields[1], fields[3])]
    assert names[0] != names[1] and all(n.startswith(EXPLAIN) for n in names)
    item = {"company": "Acme",
            "blockers": [f"required field needs a human: {n} (no stored answer for 'x')" for n in names],
            "essays": {qa.norm_label(n): 0 for n in names}}
    asked = qa.job_questions_of(item)
    assert len(asked) == 2 and asked[0]["label"] != asked[1]["label"]


# --- 3. the cover letter only into its own field --------------------------------------------


def _file(label, **kw):
    return FieldSpec(selector="#f", kind="file", label=label, name=kw.get("name", "cover_letter"),
                     elem_id=kw.get("elem_id", "cover_letter"))


@pytest.mark.parametrize(
    "label",
    ["Statement of Purpose", "Personal statement", "Letter of recommendation", "Grades / academic record",
     "Headshot", "Upload your C.V.", "Résumé / Cover Letter", "Resume / Cover Letter", "Photo"],
)
def test_the_letter_never_goes_into_another_documents_field(label):
    assert not cover_template.is_cover_field(_file(label))


@pytest.mark.parametrize("label", ["Cover Letter", "Attach", "Upload", "File", "Attachment", ""])
def test_the_cover_field_and_a_generic_one_named_for_it_still_take_the_letter(label):
    assert cover_template.is_cover_field(_file(label))


def test_a_generic_label_does_not_take_a_letter_named_for_another_document():
    assert not cover_template.is_cover_field(_file("Attach", name="transcript", elem_id="transcript"))
    assert not cover_template.is_cover_field(_file("Attach", name="cover_letter", elem_id="resume"))


# --- 4. an essay is read back exactly, and measured the way the browser does ---------------------


def test_utf16_length_counts_an_emoji_as_two():
    assert qa.utf16_len("a\U0001F600") == 3


def test_an_essay_that_is_over_the_box_in_utf16_units_parks(monkeypatch):
    _prefs(monkeypatch)
    text = "I love robots \U0001F916 and building them every single day of the week."
    assert len(text) < qa.utf16_len(text)
    _, passed = click_pass([_box(WHY, maxlength=len(text))], _lane(7, [(WHY, text)]))
    assert passed == []
    _, passed = click_pass([_box(WHY, maxlength=qa.utf16_len(text))], _lane(7, [(WHY, text)]))
    assert [r.value for r in passed] == [text]


def _gate(field, value, readback):
    outcome = FillOutcome(field, None, value, readback, True, source="stored")
    return submit._digest_blockers(TriageDigest(1, "u", "greenhouse", [outcome], [], [], []), require_sources=True)


def test_an_optional_essay_cut_short_by_the_page_blocks_the_click():
    field = FieldSpec(selector="#t", kind="textarea", label=WHY)
    assert not _gate(field, ESSAY, ESSAY)
    assert _gate(field, ESSAY, ESSAY[:-3])


def test_a_required_essay_cut_short_by_the_page_blocks_the_click():
    assert not _gate(_box(WHY), ESSAY, ESSAY)
    assert _gate(_box(WHY), ESSAY, ESSAY[:-3])


# --- 5. one line per value in the letter ---------------------------------------------------


def test_line_breaks_in_company_and_title_do_not_reach_the_letter():
    out = cover_template.substitute("Dear {{company}} team, re {{role}}.", "Acme\nCorp\r\n\tInc", "Data  Analyst\x00")
    assert out == "Dear Acme Corp Inc team, re Data Analyst."


# --- 6. the bank's company warning ----------------------------------------------------------


@pytest.mark.parametrize(
    "known,text",
    [("Stripe, Inc.", "I admire Stripe and its developers."),
     ("Meta Platforms", "Working at Meta taught me scale."),
     ("Goldman Sachs", "My internship at Goldman was a stretch.")],
)
def test_the_bank_warns_on_a_shortened_company_name(known, text):
    assert answer_bank.other_companies(text, "Acme", [known]) == [known]


def test_the_bank_does_not_warn_about_the_postings_own_company():
    assert answer_bank.other_companies("I love Stripe.", "Stripe, Inc.", ["Stripe"]) == []
    assert answer_bank.other_companies("I love Goldman.", "Goldman Sachs", ["Goldman Sachs"]) == []
