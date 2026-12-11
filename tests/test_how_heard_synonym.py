"""A stored "company website" how-heard answer against menus that word it differently."""

from __future__ import annotations

import pytest

from jobhunt.apply_assist import solve
from jobhunt.apply_assist.schema import FieldSpec

STORED = {"how_heard": "Company website"}

LISTS = [
    ("Rocket Lab", "How did you hear about us?",
     ["Campus", "Company Website", "Company Social Media", "Event - Industry"], "Company Website"),
    ("Coinbase", "How did you hear about us?",
     ["Career Page", "LinkedIn", "Indeed", "BuiltIn", "Job Board", "Glassdoor"], "Career Page"),
    ("Varda Space", "How did you find this role?",
     ["Varda Careers Page", "Varda Ad (Shuttle, Billboard)", "LinkedIn",
      "Job Boards (Indeed, Glassdoor)", "University or College"], "Varda Careers Page"),
    ("Formlabs", "How did you hear about us?",
     ["Family or Friend", "Current Employee", "Formlabs Event", "College Campus", "Google"], None),
    ("Anduril", "How did you hear about Anduril?",
     ["Google job search", "News coverage of Anduril", "Don't Work at Anduril campaign",
      "Friend/know someone at the company", "Outreach"], None),
    ("Lucid", "How did you learn about this opportunity?",
     ["LinkedIn", "Indeed", "Social media post (not LinkedIn)", "Betterteam",
      "Job Board (Other)", "Employee referral", "College / University"], None),
    ("Acme", "How did you hear about us?",
     ["Acme Careers Page", "Website", "LinkedIn"], None),  # two candidates
]


@pytest.mark.parametrize("company,label,options,expected", LISTS)
@pytest.mark.parametrize("autoapply", [False, True])
def test_a_company_site_answer_takes_the_one_synonym_option_or_parks(
    company, label, options, expected, autoapply
):
    field = FieldSpec(selector="#f", kind="select", label=label, options=options, required=True)
    res = solve._resolve_one(field, dict(STORED), None, None, company, autoapply=autoapply)
    if expected is None:
        assert res.action == "ask"
    else:
        assert (res.action, res.value) == ("fill", expected)


@pytest.mark.parametrize("company,label,options,expected", LISTS)
def test_an_unseen_menu_gets_a_rule_that_picks_the_same_option(company, label, options, expected):
    args = [STORED["how_heard"], company]
    assert solve.pick_option("how_heard_synonym", args, options) == expected


def test_other_stored_answers_are_untouched():
    field = FieldSpec(selector="#f", kind="select", label="How did you hear about us?",
                      options=["Career Page", "LinkedIn"], required=True)
    res = solve._resolve_one(field, {"how_heard": "LinkedIn"}, None, None, "Coinbase")
    assert (res.action, res.value) == ("fill", "LinkedIn")
    assert solve.pick_option("how_heard_synonym", ["LinkedIn", ""], ["Career Page", "LinkedIn"]) is None
