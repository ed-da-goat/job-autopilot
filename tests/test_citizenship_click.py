"""Opt-in click-mode behaviors: [autoapply] answer_citizenship and max_blocked_streak."""

from __future__ import annotations

import dataclasses

import pytest

from jobhunt import eligibility
from jobhunt.apply_assist import provenance
from jobhunt.apply_assist.schema import FieldSpec
from jobhunt.apply_assist.solve import resolve
from jobhunt.autoapply import AutoApplyConfig
from jobhunt.eligibility import AutoApplyLimits, load_autoapply

MENU = [
    "1) U.S. citizen or national of the United States",
    "2) U.S. lawful permanent resident",
    "3) Refugee under 8 U.S.C 1157",
    "4) Other",
]
BASE = {"work_authorization": "Yes", "sponsorship": "No", "full_name": "Pat Doe"}


def _source(label, kind, options, status, monkeypatch, *, on):
    prefs = dataclasses.replace(
        eligibility.user_preferences(),
        autoapply=AutoApplyLimits(answer_citizenship=on),
    )
    monkeypatch.setattr(eligibility, "user_preferences", lambda: prefs)
    answers = dict(BASE, **({"citizenship": status} if status else {}))
    field = FieldSpec(selector="#q", kind=kind, label=label, options=list(options), required=True)
    res = resolve([field], answers, None, autoapply=True)[0]
    return res, provenance.source_of(res, answers, None)


ANSWERABLE = [
    ("Citizenship Status", "select", MENU, MENU[0]),
    ("Are you a U.S. citizen, U.S. lawful permanent resident, or protected individual as defined by "
     "the ITAR requirements stated above?", "radio", ["Yes", "No"], "Yes"),
    ("Are you a U.S. person under ITAR?", "radio", ["Yes", "No"], "Yes"),
]


@pytest.mark.parametrize("label,kind,options,value", ANSWERABLE)
def test_on_and_us_citizen_the_answer_is_sourced(label, kind, options, value, monkeypatch):
    res, source = _source(label, kind, options, "us_citizen", monkeypatch, on=True)
    assert (res.action, res.value, source) == ("fill", value, "derived")


@pytest.mark.parametrize("label,kind,options,value", ANSWERABLE)
def test_default_off_still_holds(label, kind, options, value, monkeypatch):
    res, source = _source(label, kind, options, "us_citizen", monkeypatch, on=False)
    assert source == ""


@pytest.mark.parametrize("label,kind,options,value", ANSWERABLE)
@pytest.mark.parametrize("status", ["permanent_resident", "other", ""])
def test_on_but_not_a_citizen_holds(label, kind, options, value, status, monkeypatch):
    _, source = _source(label, kind, options, status, monkeypatch, on=True)
    assert source == ""


HELD = [
    ("Citizenship Status", "select", MENU + ["5) U.S. citizen born abroad"]),  # two qualifying
    ("Citizenship Status", "select", ["Refugee", "Other", "Green Card holder"]),  # none qualifying
    ("Are you a U.S. citizen or U.S. person? Do you hold dual citizenship?", "radio", ["Yes", "No"]),
    ("Are you a citizen of any other country besides the U.S.?", "radio", ["Yes", "No"]),
    ("Are you a U.S. person under ITAR? Is your spouse also a U.S. person?", "radio", ["Yes", "No"]),
    ("Do you hold a U.S. security clearance? Are you a U.S. citizen?", "radio", ["Yes", "No"]),
    ("Would you require an export license under the circumstances described below?", "radio", ["Yes", "No"]),
    ("Are you any of the following: a U.S. citizen, a lawful permanent resident, a refugee? "
     "(export controls)", "radio", ["Yes", "No"]),
]


@pytest.mark.parametrize("label,kind,options", HELD)
def test_near_misses_hold_even_when_on(label, kind, options, monkeypatch):
    _, source = _source(label, kind, options, "us_citizen", monkeypatch, on=True)
    assert source == ""


@pytest.mark.parametrize(
    ("body", "expected"),
    [({}, False), ({"answer_citizenship": True}, True), ({"answer_citizenship": False}, False)],
)
def test_answer_citizenship_setting(body, expected):
    assert load_autoapply(body).answer_citizenship is expected
    assert AutoApplyLimits().answer_citizenship is False


def test_answer_citizenship_rejects_a_non_boolean():
    with pytest.raises(ValueError, match="answer_citizenship"):
        load_autoapply({"answer_citizenship": "yes"})


def test_max_blocked_streak_setting():
    assert load_autoapply({}).max_blocked_streak == 15
    assert load_autoapply({"max_blocked_streak": 1000}).max_blocked_streak == 1000
    for bad in (0, 5001, "9", True, 1.5):
        with pytest.raises(ValueError, match="max_blocked_streak"):
            load_autoapply({"max_blocked_streak": bad})


def test_the_run_stop_follows_the_setting(monkeypatch):
    assert AutoApplyConfig().max_consecutive_blocked == 15
    prefs = dataclasses.replace(
        eligibility.user_preferences(), autoapply=AutoApplyLimits(max_blocked_streak=1000)
    )
    monkeypatch.setattr(eligibility, "user_preferences", lambda: prefs)
    assert AutoApplyConfig().max_consecutive_blocked == 1000
