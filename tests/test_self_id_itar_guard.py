"""Auto-send never answers a self-ID or ITAR question whose wording is negated, redefines
Yes/No, or is a double negative. Each case below was or could be a false answer."""

from __future__ import annotations

import pytest

from jobhunt.apply_assist import self_id
from jobhunt.apply_assist.schema import FieldSpec
from tests.test_click_invariant import _derived, _forged, field

DECL = "Decline to self-identify"
VET = ["I am not a protected veteran", "I identify as a protected veteran", DECL]
DIS = ["Yes, I have a disability", "No, I do not have a disability", DECL]
ITAR_OPTS = ["US citizen", "Lawful permanent resident (ie green card holder)",
             "Other work authorization or visa status", "Not a US person"]
CITIZEN = {"citizenship": "us_citizen"}


@pytest.mark.parametrize(
    "label,options,stored,key",
    [
        # negated question wording
        ("Are you NOT a protected veteran?", VET, {"veteran_status": "Not a protected veteran"}, "veteran_status"),
        ("I am not a protected veteran. Which applies?", VET, {"veteran_status": "Not a protected veteran"}, "veteran_status"),
        ("Do you not have a disability?", DIS, {"disability_status": "No"}, "disability_status"),
        ("Do you NOT identify as female?", ["Male", "Female", DECL], {"gender": "Male"}, "gender"),
        # the question redefines Yes/No
        ("Veteran status. Select No if you are a protected veteran", VET, {"veteran_status": "Not a protected veteran"}, "veteran_status"),
        ("Disability: answer Yes if you do not have a disability", DIS, {"disability_status": "No"}, "disability_status"),
        # double negative inside the option
        ("Veteran Status", ["I am not not a protected veteran", DECL], {"veteran_status": "Not a protected veteran"}, "veteran_status"),
        ("Disability Status", ["No, I do not have no disability", DECL], {"disability_status": "No"}, "disability_status"),
    ],
)
def test_twisted_self_id_is_never_answered(monkeypatch, label, options, stored, key):
    target = field(label, "select", options)
    assert self_id.answer(target, key, stored) is None
    # at most the decline option (the lane's long-standing answer) may pass, never a real pick
    assert set(_derived(monkeypatch, target, stored)) <= {DECL}
    for option in options:
        if option != DECL:
            assert _forged(monkeypatch, target, key, option, stored) == ""


def test_plain_self_id_still_derives_and_the_exact_meaning_is_matched(monkeypatch):
    target = field("Veteran Status", "select", VET)
    mine = {"veteran_status": "Not a protected veteran"}
    assert _derived(monkeypatch, target, mine) == ["I am not a protected veteran"]
    assert _forged(monkeypatch, target, "veteran_status", "I am not a protected veteran", mine) == "derived"
    # "not a veteran" is a different fact from "not a protected veteran"
    other = field("Veteran Status", "select", ["I am not a veteran", "I am a protected veteran", DECL])
    assert self_id.answer(other, "veteran_status", mine) is None
    assert _forged(monkeypatch, other, "veteran_status", "I am not a veteran", mine) == ""
    assert _forged(monkeypatch, target, "veteran_status", "I identify as a protected veteran", mine) == ""


@pytest.mark.parametrize(
    "label,options",
    [
        ("Are you NOT a U.S. person under ITAR?", ["Yes", "No"]),
        ("Are you a U.S. person under ITAR? Select No if you require sponsorship", ["Yes", "No"]),
        ("Are you a US Person under ITAR (22 CFR 120.15)? Please select appropriate response:", ITAR_OPTS),
        ("Are you a U.S. person?", ["Yes, I am a U.S. Person", "No, I am not a U.S. Person"]),
    ],
)
def test_itar_is_never_answered_in_auto_send(monkeypatch, label, options):
    target = field(label, "select", options)
    assert _derived(monkeypatch, target, CITIZEN) == []
    for option in options:
        assert _forged(monkeypatch, target, "citizenship", option, CITIZEN) == ""


def test_negated_itar_label_gets_no_prefill_either():
    from jobhunt.apply_assist import citizenship

    for label in ("Are you NOT a U.S. person?", "Are you a U.S. person? Select No if you are not"):
        target = FieldSpec(selector="#q", kind="select", label=label, options=["Yes", "No"], required=True)
        assert citizenship.answer(target, CITIZEN) is None
