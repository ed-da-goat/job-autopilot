"""Standard U.S. wordings the unattended lane answers from the student's own stored answers.

A real run held back "Will you require sponsorship from Acme for employment now or in the
future (e.g, H1B visa)?" and its kin with "no stored answer", though the student had stored
sponsorship, work authorization, onsite, school and start date. Each wording below fills from
the stored key in click mode; near-misses stay held for the student.
"""

from __future__ import annotations

from datetime import date

import pytest

from tests.test_click_invariant import YES_NO, _derived, field

STORED = {
    "sponsorship": "No",
    "work_authorization": "Yes",
    "onsite_ok": "Yes",
    "school": "Example State University",
    "start_date": "2027-05-10",
    "gpa": "3.75",
    "degree": "B.S. Industrial Engineering",
}
STANDING = {
    "school": "Example State University",
    "earliest_start": date(2027, 5, 10),
}

FILLS = [
    ("Will you require sponsorship from Acme for employment now or in the future (e.g, H1B visa)?*", "No"),
    ("Do you require visa sponsorship for employment in the USA?", "No"),
    (
        "Do you now, or will you in the future, need sponsorship from an employer in order to obtain, "
        "extend or renew your authorization to work in the US?",
        "No",
    ),
    (
        "Will you, now or in the future, require sponsorship (H1B, F1, J1, TN, etc.) "
        "for employment in the United States?*",
        "No",
    ),
    ("Are you legally authorized to work for any employer in the United States?", "Yes"),
    ("U.S. WORK AUTHORIZATION*", "Yes"),
    ("Are you willing to work in-person for 12 weeks during the internship?", "Yes"),
]


@pytest.mark.parametrize("label,want", FILLS)
@pytest.mark.parametrize("kind", ["select", "radio"])
def test_standard_us_wording_fills_from_the_stored_key(monkeypatch, label, want, kind):
    assert _derived(monkeypatch, field(label, kind, YES_NO), STORED, **STANDING) == [want]


def test_school_with_an_other_note_fills_the_stored_school(monkeypatch):
    label = 'Which university are you currently attending? Select "Other" if not listed*'
    got = _derived(monkeypatch, field(label, "text"), STORED, **STANDING)
    assert got == ["Example State University"]


def test_a_typed_start_date_fills_the_stored_start_date(monkeypatch):
    target = field("Preferred Internship/Co-Op Start Date*", "text")
    assert _derived(monkeypatch, target, STORED, **STANDING) == ["2027-05-10"]


def test_gpa_to_a_four_point_scale_fills_the_stored_gpa(monkeypatch):
    label = "Undergrad GPA: Please convert your GPA to a 4.0 scale."
    assert _derived(monkeypatch, field(label, "text"), STORED, **STANDING) == ["3.75"]


NEAR_MISSES = [
    "Will you require sponsorship from your spouse?",
    "Do you require visa sponsorship for employment in Canada?",
    "Do you require visa sponsorship for employment in the United Kingdom?",
    "Will you, now or in the future, require sponsorship (H1B, F1, J1, TN, etc.) for employment in Germany?",
    "Do you now, or will you in the future, need sponsorship from an employer "
    "in order to renew your authorization to work in Canada?",
    "Are you legally authorized to work for any employer in Canada?",
    "Is your spouse legally authorized to work for any employer in the United States?",
    "Are you willing to work in-person for 12 weeks in Berlin?",
    "Will your friend require sponsorship from Acme for employment in the USA?",
    "Do you know anyone who will require visa sponsorship for employment in the USA?",
]


@pytest.mark.parametrize("label", NEAR_MISSES)
def test_near_misses_stay_held(monkeypatch, label):
    for kind in ("select", "radio"):
        assert _derived(monkeypatch, field(label, kind, YES_NO), STORED, **STANDING) == []


@pytest.mark.parametrize(
    "label",
    ["U.S. WORK AUTHORIZATION*", "Do you require visa sponsorship for employment in the USA?"],
)
def test_a_choice_that_is_not_bare_yes_no_stays_held(monkeypatch, label):
    options = ["Yes, I am a U.S. citizen", "No"]
    assert _derived(monkeypatch, field(label, "select", options), STORED, **STANDING) == []


def test_a_checkbox_is_never_ticked(monkeypatch):
    target = field("Do you require visa sponsorship for employment in the USA?", "checkbox")
    assert _derived(monkeypatch, target, STORED, **STANDING) == []


def test_export_control_attestation_stays_held(monkeypatch):
    label = (
        "EXPORT CONTROLS - This position requires access to information subject to U.S. export "
        "controls. Are you a U.S. person?"
    )
    assert _derived(monkeypatch, field(label, "select", YES_NO), STORED, **STANDING) == []
