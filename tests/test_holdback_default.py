"""The unattended lane holds back any question about someone else or a past job.

A keyword ("title", "start date", "location") says what kind of value is asked, never
whose. These labels used to be answered with the student's own stored answer (v0.1.7).
"""

from __future__ import annotations

import pytest

import tests.test_click_invariant as T

STORED = {
    **T.EMPTY,
    "gpa": "3.8", "school": "Georgia Institute of Technology", "degree": "B.S. Computer Science",
    "notice_period": "2 weeks", "start_date": "June 1, 2027", "salary_expectation": "90000",
    "current_employer": "Acme", "current_company": "Acme", "current_title": "Intern",
    "location": "Atlanta, GA", "pronouns": "he/him",
}

HELD = [
    "Start date of your previous job",
    "Current title of your referrer",
    "Notice period required by your manager",
    "Location of your reference",
    "Spouse current employer",
    "Current employer of your reference",
    "Salary at last job",
    "Pronouns of emergency contact",
    "Parents' school",
    "College attended by your father",
    "High school GPA",
    "Undergraduate GPA (graduate students)",
    "Current title of your supervisor",
    "Previous employer",
    "Reference's current company",
]

OWN = [  # still filled from the student's own stored answer
    ("GPA", "text", [], "3.8"),
    ("School", "text", [], "Georgia Institute of Technology"),
    ("Degree", "text", [], "B.S. Computer Science"),
    ("Current employer", "text", [], "Acme"),
    ("Current or most recent job title", "text", [], "Intern"),
    ("Earliest start date", "text", [], "June 1, 2027"),
    ("Notice period", "text", [], "2 weeks"),
]


@pytest.fixture
def prefs(monkeypatch):
    T._prefs(monkeypatch)


def _filled(label, kind="text", options=()):
    _, passed = T.click_pass([T.field(label, kind, options)], T.lane_answers(STORED, T.POSTING))
    return [r.value for r in passed]


@pytest.mark.parametrize("label", HELD)
def test_question_about_someone_else_is_held_back(prefs, label):
    assert _filled(label) == []


@pytest.mark.parametrize("label,kind,options,value", OWN)
def test_question_about_the_applicant_still_filled(prefs, label, kind, options, value):
    assert _filled(label, kind, options) == [value]
