# ruff: noqa: F811
"""Autopilot UX gaps: practice blocks reach the answer flow, plain Check-its-work lines, one
required-marker normaliser, the address and age standard questions, the practice report."""

from __future__ import annotations

import json

import pytest

from jobhunt import autopilot_state, needs_you_text
from jobhunt.apply_assist import questions as qa
from tests.test_autopilot_api import http  # noqa: F401  # the fixture
from tests.test_autopilot_questions import _park, _qs

# What a practice run of a Lever form writes (one blocker per required field).
PRACTICE = [
    "required field needs a human: Current Street Address ✱ (no stored answer for 'address_street')",
    "required field needs a human: Current Address (City) ✱ (unrecognized field)",
    "required field needs a human: Are you over the age of 18? ✱ (unrecognized field)",
    "required field needs a human: Have you ever worked at Gopuff? ✱ (no stored answer for 'prior_relationship')",
    "required field needs a human: Do you currently work for Gopuff? ✱ (unrecognized field)",
    "required field needs a human: Do you consent to texts from the recruiting team at Gopuff? (unrecognized field)",
]


def test_practice_block_feeds_questions_and_needs_you_with_plain_items(http):
    _park(autopilot_state._home(), 7, "Gopuff", PRACTICE)
    qs = _qs(http)
    assert "custom:are you over the age of 18" in qs and "custom:current address city" in qs
    assert not any("worked at gopuff" in i or "work for gopuff" in i or "consent" in i for i in qs)
    assert not any("✱" in q["label"] for q in qs.values())
    state = http.get("/api/autopilot").json()
    assert [n["posting_id"] for n in state["needs_you"]] == [7]
    lines = state["needs_you"][0]["items"]
    assert "Answer on the form: Have you ever worked at Gopuff?" in lines
    assert "Answer on the form: Do you currently work for Gopuff?" in lines
    assert "Answer: Current Street Address" in lines
    assert not any("required field" in line or "✱" in line for line in lines)


def test_answering_requeues_but_leaves_the_on_form_items_in_needs_you(http):
    root = _park(autopilot_state._home(), 7, "Gopuff", PRACTICE)
    for qid, value in (("custom:are you over the age of 18", "Yes"), ("custom:current address city", "Atlanta"),
                       ("address_street", "1 Main St")):
        r = http.post("/api/autopilot/answer", json={"id": qid, "value": value})
        if qid == "address_street":
            assert r.status_code == 200  # a standard question now, so it may be stored
    assert json.loads((root / "blocked.json").read_text()) == {}  # re-queued as today
    items = http.get("/api/autopilot").json()["needs_you"][0]["items"]
    assert items == [
        "Answer on the form: Have you ever worked at Gopuff?",
        "Answer on the form: Do you currently work for Gopuff?",
        "Agree or decline on the form: Do you consent to texts from the recruiting team at Gopuff?",
    ]


def test_check_its_work_rows_carry_plain_items(http):
    root = _park(autopilot_state._home(), 7, "Gopuff", PRACTICE)
    reason = "; ".join(PRACTICE)
    with (root / "outcomes.jsonl").open("w", encoding="utf-8") as fh:
        fh.write(json.dumps({"posting_id": 7, "company": "Gopuff", "title": "Associate", "status": "blocked",
                             "reason": reason, "at": "2026-12-01", "audit_dir": ""}) + "\n")
        fh.write(json.dumps({"posting_id": 8, "company": "Acme", "title": "Analyst", "status": "dry_run_ok",
                             "reason": "gate passed; nothing clicked (dry run)", "at": "2026-12-01", "audit_dir": ""}) + "\n")
    recent = {r["posting_id"]: r for r in http.get("/api/autopilot").json()["recent"]}
    assert recent[7]["outcome"] == "parked" and len(recent[7]["items"]) == len(PRACTICE)
    assert recent[7]["items"][0] == "Answer: Current Street Address"
    assert not any("required field" in x or "✱" in x for x in recent[7]["items"])
    assert "items" not in recent[8]  # a practice run that worked has nothing to do


@pytest.mark.parametrize("mark", ["✱", "*", "⁎", "＊", "(required)", "[Required]"])
def test_required_markers_are_stripped_and_keying_is_stable(mark):
    assert qa.clean_label(f"Street Address {mark}") == "Street Address"
    assert qa.clean_label(f"Street Address{mark}") == "Street Address"
    assert qa.custom_key(f"Street Address {mark}") == qa.custom_key("Street Address") == "custom:street address"


def test_street_address_heavy_asterisk_and_star_are_the_same_question():
    assert qa.custom_key("Street Address ✱") == qa.custom_key("Street Address *")
    assert needs_you_text.plain_items({"blockers": [
        "required field needs a human: Street Address ✱ (unrecognized field)"]}) == ["Answer: Street Address"]


def test_standard_list_has_address_and_age_but_not_company_questions(http):
    for key in ("address_street", "address_city", "address_state", "address_zip", "country"):
        assert key in qa.STANDARD
    qs = _qs(http)
    assert qs[qa.AGE_18_ID]["kind"] == "yesno" and qs[qa.AGE_18_ID]["label"] == "Are you at least 18 years old?"
    assert all(k in qs for k in ("address_street", "address_city", "address_state", "address_zip"))
    r = http.post("/api/autopilot/answer", json={"id": qa.AGE_18_ID, "value": "yes"})
    assert r.status_code == 200 and qa.AGE_18_ID not in {q["id"] for q in r.json()["questions"]}


@pytest.mark.parametrize("label", [
    "Have you ever worked at Acme?", "Do you currently work for Acme Corp?",
    "Have you previously been employed by Acme?", "Are you a current or former employee of Acme?",
])
def test_company_questions_are_never_offered_or_stored_from_the_list(http, label):
    assert qa.storable_question(f"required field needs a human: {label} (unrecognized field)") is None
    r = http.post("/api/autopilot/answer", json={"id": qa.custom_key(label), "value": "No"})
    assert r.status_code == 400 and "about the company" in r.json()["error"]
    assert needs_you_text.plain_items({"blockers": [f"required field needs a human: {label} (unrecognized field)"]}) == [
        f"Answer on the form: {label}"]


def test_ordinary_questions_are_still_storable():
    for label in ("Are you at least 18 years old?", "Do you hold an active security clearance?"):
        assert qa.refusal(qa.custom_key(label), label) == ""


LOG = ("autoapply run (dry): {n} reached the browser\nstopped: {stop}\nskipped: {skipped}\n"
       "digest and needs-you list: data/autoapply/\n")


def test_practice_report_says_how_many_ran_and_why_it_stopped():
    log = LOG.format(n=1, stop="pool exhausted", skipped="already_dry_run 1, dry_company_cap 4, hard_req:years 2")
    text = autopilot_state.practice_report(log, 1, 10)
    assert text.startswith("Ran 1. 7 skipped: already practised at that company, ")
    assert "already practised" in text and "asks for more than your resume shows" in text
    assert text.endswith("1 of 10 practice runs done. Find more jobs or widen your cities to practise more.")


def test_practice_report_when_all_ten_are_done():
    log = LOG.format(n=3, stop="dry run complete: review, then arm", skipped="dry_company_cap 1")
    assert autopilot_state.practice_report(log, 10, 10) == (
        "Ran 3. 1 skipped: already practised at that company. All 10 practice runs are done.")


def test_practice_report_with_no_log_still_reads_plainly():
    assert autopilot_state.practice_report("", 0, 10).startswith("Ran 0. 0 of 10 practice runs done.")
