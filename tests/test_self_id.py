"""Voluntary self-identification: the student's own stored choice is picked when the form names
exactly one option for it; every other case keeps the decline the lane always gave."""

from __future__ import annotations

import pytest

from jobhunt.apply_assist.schema import FieldSpec
from jobhunt.apply_assist.solve import pick_option, resolve

BASE = {"full_name": "Pat Doe", "work_authorization": "Yes", "sponsorship": "No"}
DECLINE = "I do not wish to answer"


def one(label, options, stored=None, kind="select", required=True, overridden=False, **extra):
    answers = dict(BASE, **(stored or {}))
    f = FieldSpec(selector="#q", kind=kind, label=label, options=list(options), required=required)
    return resolve([f], answers, None, autoapply=True)[0]


GENDER = ["Male", "Female", "Non-binary", DECLINE]
RACE = [
    "American Indian or Alaska Native", "Asian", "Black or African American",
    "Hispanic or Latino", "Native Hawaiian or Other Pacific Islander", "White",
    "Two or more races", DECLINE,
]
BUNDLED = [
    "Hispanic or Latino", "White (Not Hispanic or Latino)", "Asian (Not Hispanic or Latino)",
    "Black or African American (Not Hispanic or Latino)", DECLINE,
]
VET = [
    "I am not a protected veteran",
    "I identify as one or more of the classifications of protected veteran",
    "I don't wish to answer",
]
VET2 = ["I identify as not a protected veteran", "I am a protected veteran", "Decline to self-identify"]
DIS = [
    "Yes, I have a disability, or have had one in the past",
    "No, I do not have a disability and have not had one in the past",
    "I do not want to answer",
]
DIS2 = ["Yes, I have a disability", "No, I don't have a disability", "Decline to self-identify"]


@pytest.mark.parametrize(
    "label,options,stored,expected",
    [
        ("Gender", GENDER, {"gender": "Male"}, "Male"),
        ("Gender", ["Man", "Woman", "Non-binary", DECLINE], {"gender": "Male"}, "Man"),
        ("Gender", ["Man", "Woman", "Non-binary", DECLINE], {"gender": "Female"}, "Woman"),
        ("Gender", GENDER, {"gender": "Non-binary"}, "Non-binary"),
        ("Race", RACE, {"race_ethnicity": "Asian"}, "Asian"),
        ("Race", RACE, {"race_ethnicity": "Two or more races"}, "Two or more races"),
        ("Race/Ethnicity", BUNDLED, {"race_ethnicity": "Asian", "hispanic_latino": "No"},
         "Asian (Not Hispanic or Latino)"),
        ("Race/Ethnicity", BUNDLED, {"race_ethnicity": "Hispanic or Latino", "hispanic_latino": "Yes"},
         "Hispanic or Latino"),
        ("Are you Hispanic/Latino?", ["Yes", "No", DECLINE], {"hispanic_latino": "No"}, "No"),
        ("Veteran Status", VET, {"veteran_status": "Not a protected veteran"}, VET[0]),
        ("Veteran Status", VET2, {"veteran_status": "Not a protected veteran"}, VET2[0]),
        ("Veteran Status", VET2, {"veteran_status": "Protected veteran"}, VET2[1]),
        ("Disability Status", DIS, {"disability_status": "No"}, DIS[1]),
        ("Disability Status", DIS2, {"disability_status": "No"}, DIS2[1]),
        ("Disability Status", DIS2, {"disability_status": "Yes"}, DIS2[0]),
    ],
)
def test_stored_choice_picks_the_one_matching_option(label, options, stored, expected):
    res = one(label, options, stored)
    assert (res.action, res.value) == ("fill", expected)


def test_optional_question_is_answered_when_a_choice_is_stored():
    res = one("Gender", GENDER, {"gender": "Female"}, required=False)
    assert (res.action, res.value) == ("fill", "Female")


@pytest.mark.parametrize(
    "label,options,stored",
    [
        ("Gender", GENDER, {}),  # default unchanged
        ("Gender", GENDER, {"gender": "Decline"}),
        ("Gender", ["Male", "Female", DECLINE], {"gender": "Non-binary"}),  # no such option
        ("Gender", ["Man", "Male", DECLINE], {"gender": "Male"}),  # two options say it
        ("Race", RACE + ["Asian"], {"race_ethnicity": "Asian"}),  # duplicate option
        ("Race/Ethnicity", BUNDLED, {"race_ethnicity": "Asian"}),  # bundled, no hispanic_latino
        ("Race/Ethnicity", BUNDLED, {"race_ethnicity": "Asian", "hispanic_latino": "Yes"}),
        ("Race", RACE, {"race_ethnicity": "Hispanic or Latino", "hispanic_latino": "No"}),
        ("Are you Hispanic/Latino?", ["Yes", "No", DECLINE], {}),
        ("Veteran Status", ["I am not a veteran", DECLINE], {"veteran_status": "Not a protected veteran"}),
        ("Disability Status", ["Yes", "No", DECLINE], {"disability_status": "No"}),  # bare Yes/No
        ("Gender", GENDER, {"gender": "Robot"}),
    ],
)
def test_no_unique_match_keeps_the_decline(label, options, stored):
    res = one(label, options, stored)
    declines = [o for o in options if o == DECLINE or o.lower().startswith("decline")]
    if declines:
        assert (res.action, res.value) == ("fill", declines[0])
    else:
        assert res.action == "ask"


def test_optional_question_without_a_match_stays_blank():
    res = one("Gender", GENDER, {}, required=False)
    assert res.action == "skip"
    res = one("Gender", ["Male", "Female", DECLINE], {"gender": "Non-binary"}, required=False)
    assert res.action == "skip"


@pytest.mark.parametrize(
    "label",
    ["Do you identify as transgender? (gender)", "Gender identity and sexual orientation",
     "Preferred gender pronouns", "Is your spouse a veteran? (veteran)"],
)
def test_other_questions_keep_todays_behavior(label):
    res = one(label, ["Male", "Female", "Yes", "No", DECLINE], {"gender": "Male", "veteran_status": "Protected veteran"})
    assert res.value != "Male" and res.value != "Yes"


def test_checkbox_and_mapper_override_never_use_it():
    f = FieldSpec(selector="#q", kind="checkbox", label="Male", options=[], required=False)
    assert resolve([f], dict(BASE, gender="Male"), None, autoapply=True)[0].action == "ask"
    odd = FieldSpec(selector="#q", kind="select", label="Tell us about you", options=GENDER, required=True)
    from jobhunt.apply_assist.mapper import fingerprint

    out = resolve([odd], dict(BASE, gender="Male"), None, {fingerprint(odd): "gender"}, autoapply=True)[0]
    assert out.action == "ask"


def test_assist_lane_never_fills_it():
    f = FieldSpec(selector="#q", kind="select", label="Gender", options=GENDER, required=True)
    assert resolve([f], dict(BASE, gender="Male"), None)[0].action == "ask"


def test_react_select_gets_a_menu_rule_with_decline_fallback():
    f = FieldSpec(selector="#q", kind="text", label="Gender", options=[], required=True)
    res = resolve([f], dict(BASE, gender="Male"), None, autoapply=True)[0]
    assert (res.action, res.option_rule) == ("fill", "self_id")
    assert pick_option(res.option_rule, res.option_args, GENDER) == "Male"
    # a menu with no such option falls back to its decline option
    assert pick_option(res.option_rule, res.option_args, ["Female", "Non-binary", DECLINE]) == DECLINE
    # default: still the decline placeholder rule
    plain = resolve([f], BASE, None, autoapply=True)[0]
    assert plain.option_rule == "decline"
