"""Citizenship and export-control questions: filled only from a stored citizenship status."""

from __future__ import annotations

import pytest

from jobhunt.apply_assist.schema import FieldSpec
from jobhunt.apply_assist.solve import resolve

BASE = {"work_authorization": "Yes", "sponsorship": "No", "full_name": "Pat Doe"}

ANDURIL = [
    "1) U.S. citizen or national of the United States",
    "2) U.S. lawful permanent resident",
    "3) Refugee under 8 U.S.C 1157",
    "4) Asylee under 8 U.S.C 1158",
    "5) Other",
]
EXPORT = ["A United States citizen or national", "A person lawfully admitted for permanent residence",
          "A refugee or asylee", "None of the above"]
ASTRANIS = ["I am a U.S. Citizen.", "I am a lawful permanent resident of the U.S. and Green Card Holder.",
            "I am a refugee or asylee.", "None of the above"]
YN = ["Yes", "No"]

# (label, kind, options, value for us_citizen, value for permanent_resident)
CASES = [
    ("Citizenship Status", "select", ANDURIL, ANDURIL[0], ANDURIL[1]),
    ("EXPORT CONTROLS - This position requires access to information and technology that is subject to "
     "U.S. export controls. Please select the option that applies to you.", "select", EXPORT, EXPORT[0], EXPORT[1]),
    ("This position requires access to information and technology that is subject to US export controls. "
     "Are you any of the following: a U.S. citizen, a lawful permanent resident (green card holder), "
     "a refugee or an asylee?", "radio", YN, "Yes", "Yes"),
    ("Are you a US Person under ITAR?", "radio", YN, "Yes", "Yes"),
    ("Are you a U.S. citizen, U.S. lawful permanent resident, or protected individual as defined by the "
     "ITAR requirements stated above?", "radio", YN, "Yes", "Yes"),
    ("Will you state which of the following applies to you:", "select", ASTRANIS, ASTRANIS[0], ASTRANIS[1]),
    ("Would you require an export license under the circumstances described below?", "radio",
     ["Yes", "No", "I'm not sure"], "No", "No"),
]


def _one(label, kind, options, citizenship):
    answers = dict(BASE, **({"citizenship": citizenship} if citizenship else {}))
    f = FieldSpec(selector="#q", kind=kind, label=label, options=list(options), required=True)
    return resolve([f], answers, None, autoapply=True)[0]


@pytest.mark.parametrize("label,kind,options,citizen,resident", CASES)
def test_fills_by_status(label, kind, options, citizen, resident):
    r = _one(label, kind, options, "us_citizen")
    assert (r.action, r.value) == ("fill", citizen)
    r = _one(label, kind, options, "permanent_resident")
    assert (r.action, r.value) == ("fill", resident)


@pytest.mark.parametrize("label,kind,options,citizen,resident", CASES)
@pytest.mark.parametrize("status", ["", "other"])
def test_parks_without_a_usable_status(label, kind, options, citizen, resident, status):
    r = _one(label, kind, options, status)
    assert r.action == "ask"


def test_ambiguous_options_park():
    two_citizens = ["U.S. citizen", "United States citizen (born abroad)", "U.S. lawful permanent resident"]
    combined = ["U.S. citizen, lawful permanent resident, refugee or asylee", "None of the above"]
    assert _one("Citizenship status", "select", two_citizens, "us_citizen").action == "ask"
    for status in ("us_citizen", "permanent_resident"):
        assert _one("Citizenship status", "select", combined, status).action == "ask"


def test_any_of_the_following_needs_readable_categories():
    label = "This position is subject to US export controls. Are you any of the following?"
    for status in ("us_citizen", "permanent_resident"):
        assert _one(label, "radio", YN, status).action == "ask"
    only_other = label + " a foreign national from a restricted country"
    assert _one(only_other, "radio", YN, "us_citizen").action == "ask"


def test_clearance_and_government_questions_untouched():
    for label in ("Do you hold an active U.S. security clearance? U.S. citizen required",
                  "Are you a former government official or employee?"):
        assert _one(label, "radio", YN, "us_citizen").action == "ask"


def test_a_lone_citizen_question_parks():
    assert _one("Are you a U.S. citizen?", "radio", YN, "permanent_resident").action == "ask"


def test_react_select_gets_a_menu_rule():
    """Greenhouse lists show as kind text with no options: the rule picks from the open menu."""
    from jobhunt.apply_assist.solve import MENU_ONLY_RULES, pick_option

    def rule(label, status):
        f = FieldSpec(selector="#q", kind="text", label=label, required=True)
        r = resolve([f], dict(BASE, citizenship=status), None, autoapply=True)[0]
        assert r.action == "fill" and r.option_rule in MENU_ONLY_RULES
        return lambda options: pick_option(r.option_rule, r.option_args, options)

    assert rule("Citizenship Status*", "us_citizen")(ANDURIL) == ANDURIL[0]
    assert rule("Citizenship Status*", "permanent_resident")(ANDURIL) == ANDURIL[1]
    assert rule("Citizenship Status*", "us_citizen")(["Yes", "No"]) is None
    assert rule("EXPORT CONTROLS - requires access to technology subject to U.S. export controls...",
                "us_citizen")(EXPORT) == EXPORT[0]
    assert rule("Are you a US Person under ITAR?", "permanent_resident")(YN) == "Yes"
    assert rule("Would you require an export license?", "us_citizen")(["Yes", "No", "I'm not sure"]) == "No"


def test_react_select_parks_without_status_or_readable_categories():
    for label in ("Citizenship Status*", "Are you a US Person under ITAR?"):
        f = FieldSpec(selector="#q", kind="text", label=label, required=True)
        assert resolve([f], BASE, None, autoapply=True)[0].action == "ask"
    f = FieldSpec(selector="#q", kind="text", required=True,
                  label="This position requires access to technology subject to US export controls. Are you any of the...")
    assert resolve([f], dict(BASE, citizenship="us_citizen"), None, autoapply=True)[0].action == "ask"
    f = FieldSpec(selector="#q", kind="text", label="If Citizenship Status Other, please explain:")
    assert resolve([f], dict(BASE, citizenship="us_citizen"), None, autoapply=True)[0].action == "ask"


PIVOTAL_ITAR = "Are you a US Person under ITAR (22 CFR §120.15)? Please select appropriate response:"
PIVOTAL = [
    "US citizen",
    "Lawful permanent resident (ie green card holder)",
    "A protected individual under 8 U.S.C. 1324b(a)(3) (includes refugees and asylees)",
    "Other work authorization or visa status",
    "Not a US person",
]


def test_us_person_category_list_picks_the_stored_status_option():
    assert _one(PIVOTAL_ITAR, "select", PIVOTAL, "us_citizen").value == PIVOTAL[0]
    assert _one(PIVOTAL_ITAR, "select", PIVOTAL, "permanent_resident").value == PIVOTAL[1]
    for status in ("", "other"):
        assert _one(PIVOTAL_ITAR, "select", PIVOTAL, status).action == "ask"


def test_us_person_yes_sentence_option_only_when_unambiguous():
    pair = ["Yes, I am a U.S. Person", "No, I am not a U.S. Person"]
    assert _one(PIVOTAL_ITAR, "select", pair, "us_citizen").value == pair[0]
    assert _one(PIVOTAL_ITAR, "select", pair, "").action == "ask"
    for options in (
        ["Yes, I am a U.S. Person", "Yes, with a license", "No"],  # two affirmatives
        ["Yes, I am a U.S. Person", "Unsure"],  # a non Yes/No option
        ["US citizen", "United States citizen (born abroad)", "Lawful permanent resident"],
        ["Protected individual", "Other work authorization or visa status", "Not a US person"],
    ):
        assert _one(PIVOTAL_ITAR, "select", options, "us_citizen").action == "ask"
