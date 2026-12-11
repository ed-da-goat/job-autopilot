"""Pay-expectation question labels classify as salary_expectation.

A required text question ("What is your base pay expectation?", Lever) was
reported as an unrecognized field while the student's stored
salary_expectation was there to answer it. The label tier now matches the
common phrasings of that question. Sentences that only state the company's
pay are not questions to the student and must still name nothing.
"""

from __future__ import annotations

import pytest

from jobhunt.apply_assist.keys import classify
from jobhunt.apply_assist.schema import FieldSpec


def _field(label: str) -> FieldSpec:
    return FieldSpec(selector="#f", kind="text", label=label)


PAY_EXPECTATION_LABELS = [
    "What is your base pay expectation?",
    "What are your base pay expectations?",
    "Pay expectation",
    "Pay expectations",
    "What is your expected pay?",
    "Compensation expectations",
    "What are your compensation expectations?",
    "What is your desired compensation?",
    "What is your expected hourly rate?",
    "What is your desired salary?",
]


@pytest.mark.parametrize("label", PAY_EXPECTATION_LABELS)
def test_pay_expectation_question_classifies_as_salary_expectation(label):
    assert classify(_field(label)) == "salary_expectation"


NOT_PAY_EXPECTATION_LABELS = [
    "The pay range for this role is $100,000 - $120,000.",
    "Pay transparency: we share the pay range for every posting.",
    "Our base pay for this role is $90,000 to $110,000, depending on experience.",
]


@pytest.mark.parametrize("label", NOT_PAY_EXPECTATION_LABELS)
def test_company_pay_statement_is_not_a_salary_expectation(label):
    assert classify(_field(label)) != "salary_expectation"
