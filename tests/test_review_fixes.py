"""Review fixes on nate-v015r: disability whole-option wording, questions about someone
else, pay statements, the ITAR Yes/No pair. Each case was answered falsely before."""

from __future__ import annotations

import pytest

from jobhunt.apply_assist import citizenship, self_id
from jobhunt.apply_assist.keys import classify
from jobhunt.apply_assist.schema import FieldSpec
from jobhunt.apply_assist.solve import pick_option
from tests.test_click_invariant import _forged, field

DECL = "Decline to self-identify"


def _spec(label, kind="text"):
    return FieldSpec(selector="#f", kind=kind, label=label)


@pytest.mark.parametrize(
    "stored,option",
    [
        ("Yes", "Yes, I have a disability and will require an accommodation"),
        ("Yes", "Yes, I have a disability that prevents me from performing the essential functions"),
        ("No", "No, I do not have a disability but have a record of one"),
        ("No", "No answer regarding disability"),
    ],
)
def test_disability_option_must_be_a_standard_wording(monkeypatch, stored, option):
    options = [option, DECL]
    target = field("Disability Status", "select", options)
    mine = {"disability_status": stored}
    assert self_id.pick("disability_status", stored, "", "0", options) is None
    assert _forged(monkeypatch, target, "disability_status", option, mine) == ""
    # a react-select: the rule applied to the open menu declines instead
    assert pick_option("self_id", ["disability_status", stored, "", "0"], options) == DECL


@pytest.mark.parametrize(
    "stored,option",
    [
        ("Yes", "Yes, I have a disability (or previously had a disability)"),
        ("No", "No, I do not have a disability and have not had one in the past"),
        ("No", "No, I don't have a disability"),
        ("Yes", "YES - I have a disability"),
    ],
)
def test_standard_disability_wordings_still_pass(monkeypatch, stored, option):
    options = [option, DECL]
    target = field("Disability Status", "select", options)
    mine = {"disability_status": stored}
    assert self_id.pick("disability_status", stored, "", "0", options) == option
    assert _forged(monkeypatch, target, "disability_status", option, mine) == "derived"


@pytest.mark.parametrize(
    "label,key,stored,options",
    [
        ("Is your parent a protected veteran?", "veteran_status", "Protected veteran",
         ["I am a protected veteran", "Not a protected veteran"]),
        ("Is anyone in your household a veteran? Veteran status", "veteran_status", "Protected veteran",
         ["I am a protected veteran", "I am not a protected veteran"]),
        ("Are you a surviving widow of a veteran?", "veteran_status", "Not a protected veteran",
         ["I am not a protected veteran", "I am a protected veteran"]),
        ("Does a relative have a disability?", "disability_status", "No",
         ["Yes, I have a disability", "No, I do not have a disability"]),
        ("Interviewer gender preference", "gender", "Male", ["Male", "Female"]),
        ("What is your mentor's race?", "race_ethnicity", "Asian", ["Asian", "White"]),
        ("Which gender would you prefer your mentor to be?", "gender", "Male", ["Male", "Female"]),
        ("Gender assigned at birth", "gender", "Male", ["Male", "Female"]),
        ("Legal sex", "gender", "Male", ["Male", "Female"]),
    ],
)
def test_questions_about_someone_else_are_left_alone(label, key, stored, options):
    target = field(label, "select", options)
    assert self_id.answer(target, key, {key: stored}) is None


@pytest.mark.parametrize(
    "label,key,stored,options",
    [
        ("Gender", "gender", "Male", ["Male", "Female"]),
        ("Please select your gender", "gender", "Male", ["Male", "Female"]),
        ("Race/Ethnicity", "race_ethnicity", "Asian", ["Asian", "White"]),
        ("Veteran Status", "veteran_status", "Protected veteran", ["I am a protected veteran", "Not a protected veteran"]),
        ("Disability Status", "disability_status", "No", ["Yes, I have a disability", "No, I do not have a disability"]),
    ],
)
def test_applicant_questions_still_answered(label, key, stored, options):
    assert self_id.answer(field(label, "select", options), key, {key: stored}) is not None


def test_embrace_is_not_a_race_question():
    assert "race_ethnicity" not in (classify(_spec("How do you embrace change?")) or "")
    assert "race_ethnicity" in (classify(_spec("Race", "select")) or "")


PAY_STATEMENTS = [
    "Our expected pay is $90,000 to $110,000 depending on experience.",
    "The salary range is 90000-110000.",
    "This role pays between $90k and $110k. Expected pay varies.",
    "Compensation for this role is competitive.",
    "Salary range: 80k-100k. Are you OK with this?",
    "The compensation for this role is competitive. Are you comfortable with that?",
]


@pytest.mark.parametrize("label", PAY_STATEMENTS)
@pytest.mark.parametrize("kind,options", [("text", []), ("select", ["Yes", "No"])])
def test_pay_statements_are_left_for_the_student_never_the_stored_figure(label, kind, options):
    from jobhunt.apply_assist.solve import resolve

    spec = FieldSpec(selector="#f", kind=kind, label=label, options=options, required=True)
    answers = {"full_name": "Pat Doe", "salary_expectation": "120000"}
    res = resolve([spec], answers, None, autoapply=True)[0]
    assert (res.action, res.value) == ("ask", None)


def test_pay_questions_still_classify():
    for label in ("What is your expected pay?", "Salary expectations ($)", "Desired compensation"):
        assert "salary_expectation" in (classify(_spec(label)) or "")


@pytest.mark.parametrize(
    "status,options",
    [
        ("permanent_resident", ["Yes, I am a U.S. citizen", "No"]),
        ("us_citizen", ["Yes, I am a lawful permanent resident", "No"]),
        ("us_citizen", ["Yes, I am a U.S. person and require an export license", "No"]),
    ],
)
def test_itar_yes_no_pair_never_picks_a_wrong_or_extended_yes(status, options):
    assert citizenship.derive_us_person_option(status, options) is None


def test_itar_yes_no_pair_plain_forms_still_pick():
    plain = ["Yes, I am a U.S. Person", "No, I am not"]
    assert citizenship.derive_us_person_option("us_citizen", plain) == plain[0]
    cit = ["Yes, I am a U.S. citizen", "No"]
    assert citizenship.derive_us_person_option("us_citizen", cit) == cit[0]


@pytest.mark.parametrize(
    "label,key,stored,options",
    [
        ("Is your husband a protected veteran?", "veteran_status", "Protected veteran",
         ["I am a protected veteran", "Not a protected veteran"]),
        ("Your wife's disability status", "disability_status", "No",
         ["Yes, I have a disability", "No, I do not have a disability"]),
        ("Does your son or daughter have a disability?", "disability_status", "No",
         ["Yes, I have a disability", "No, I do not have a disability"]),
        ("Gender of your roommate", "gender", "Male", ["Male", "Female"]),
        ("Your reference's veteran status", "veteran_status", "Protected veteran",
         ["I am a protected veteran", "Not a protected veteran"]),
        ("Gender of your manager", "gender", "Male", ["Male", "Female"]),
    ],
)
def test_possessive_and_other_person_labels_are_left_alone(label, key, stored, options):
    assert self_id.answer(field(label, "select", options), key, {key: stored}) is None


@pytest.mark.parametrize(
    "label,key,stored,options",
    [
        ("Gender (optional)", "gender", "Male", ["Male", "Female"]),
        ("Voluntary Self-Identification of Disability", "disability_status", "No",
         ["Yes, I have a disability", "No, I do not have a disability"]),
        ("Your race/ethnicity", "race_ethnicity", "Asian", ["Asian", "White"]),
        ("What is your gender?", "gender", "Male", ["Male", "Female"]),
        ("Are you a protected veteran?", "veteran_status", "Protected veteran",
         ["I am a protected veteran", "Not a protected veteran"]),
        ("Do you have a disability?", "disability_status", "No",
         ["Yes, I have a disability", "No, I do not have a disability"]),
        ("Your veteran status", "veteran_status", "Protected veteran",
         ["I am a protected veteran", "Not a protected veteran"]),
    ],
)
def test_allowlisted_applicant_labels_are_answered(label, key, stored, options):
    assert self_id.answer(field(label, "select", options), key, {key: stored}) is not None


@pytest.mark.parametrize(
    "label,placeholder,key,stored,options",
    [
        ("Gender", "Gender of your emergency contact", "gender", "Female", ["Male", "Female"]),
        ("Race", "Race of the person you are referring", "race_ethnicity", "White", ["Asian", "White"]),
    ],
)
def test_a_placeholder_naming_someone_else_declines(label, placeholder, key, stored, options):
    target = FieldSpec(selector="#f", kind="select", label=label, placeholder=placeholder, options=options, required=True)
    assert self_id.answer(target, key, {key: stored}) is None
    plain = FieldSpec(selector="#f", kind="select", label=label, placeholder="Select...", options=options, required=True)
    assert self_id.answer(plain, key, {key: stored}) is not None


@pytest.mark.parametrize(
    "label",
    [
        "Do you identify as an ally to the gender equity ERG",
        "I identify as the following gender for the ERG I lead",
        "Do you identify as a caregiver of a protected veteran?",
        "Do you identify as a caregiver for someone with a disability?",
    ],
)
@pytest.mark.parametrize("key,stored,options", [
    ("gender", "Male", ["Male", "Female"]),
    ("veteran_status", "Protected veteran", ["I am a protected veteran", "Not a protected veteran"]),
    ("disability_status", "No", ["Yes, I have a disability", "No, I do not have a disability"]),
])
def test_identify_as_accepts_only_a_self_id_noun(label, key, stored, options):
    assert self_id.answer(field(label, "select", options), key, {key: stored}) is None


def test_identify_as_with_a_plain_category_still_answers():
    target = field("Do you identify as female?", "select", ["Male", "Female"])
    assert self_id.answer(target, "gender", {"gender": "Female"}) is not None


@pytest.mark.parametrize(
    "label",
    [
        "Salary is competitive and in line with market. Will this work for you?",
        "The salary is ninety thousand dollars. Does that work?",
    ],
)
def test_will_this_work_pay_questions_are_left_for_the_student(label):
    from jobhunt.apply_assist.solve import resolve

    for kind, options in (("text", []), ("select", ["Yes", "No"])):
        spec = FieldSpec(selector="#f", kind=kind, label=label, options=options, required=True)
        res = resolve([spec], {"full_name": "Pat Doe", "salary_expectation": "85000"}, None, autoapply=True)[0]
        assert (res.semantic_key, res.action, res.value) == ("salary_expectation", "ask", None)


@pytest.mark.parametrize(
    "label",
    [
        "The expected pay for this role is $95,000 - $110,000 per year. Is this within your expectations?",
        "Salary for this internship is set by the program. Does it work for you?",
    ],
)
def test_fourth_review_pay_questions_are_left_for_the_student(label):
    from jobhunt.apply_assist.solve import resolve

    for kind, options in (("text", []), ("select", ["Yes", "No"])):
        spec = FieldSpec(selector="#f", kind=kind, label=label, options=options, required=True)
        res = resolve([spec], {"full_name": "Pat Doe", "salary_expectation": "85000"}, None, autoapply=True)[0]
        assert (res.semantic_key, res.action, res.value) == ("salary_expectation", "ask", None)
