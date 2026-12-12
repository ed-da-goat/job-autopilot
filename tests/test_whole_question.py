"""The unattended lane answers only a question a whole-question rule recognizes.

A keyword ("title", "phone", "location", "sponsorship") says what kind of value is asked,
never whose. tests/test_holdback_default.py covers wording a denylist can name; these labels
about someone else or an odd framing avoid every denylist term, so only the allowlist
(jobhunt/apply_assist/whole_question.py) holds them back.
"""

from __future__ import annotations

import pytest

import tests.test_click_invariant as T
from jobhunt.apply_assist.keys import asks_about_someone_else, classify

STORED = {
    **T.EMPTY,
    "gpa": "3.8", "school": "Georgia Institute of Technology", "degree": "B.S. Computer Science",
    "field_of_study": "Computer Science",
    "notice_period": "2 weeks", "start_date": "June 1, 2027", "salary_expectation": "90000",
    "current_employer": "Acme", "current_company": "Acme", "current_title": "Intern",
    "location": "Atlanta, GA", "country": "United States", "linkedin": "https://linkedin.com/in/jordan-quill",
    "github": "https://github.com/jordanquill", "website": "https://jordan.example.com",
    "work_authorization": "Yes", "sponsorship": "No", "willing_to_relocate": "Yes", "onsite_ok": "Yes",
    "how_heard": "Company website",
    "custom:are you at least 18 years old": "Yes",
}

# Each names a key by keyword, is about someone else or a framing the stored answers do
# not answer, and avoids every term of the 992c0c0 denylist.
HELD = [
    "Who referred you, and what do they do?",
    "What is the job title of the person who told you about this role?",
    "When did your most recent role begin?",
    "Your recruiter's office location",
    "Email address of the person who referred you",
    "Phone number of the hiring manager",
    "What is your friend's phone number?",
    "LinkedIn profile of the person who recommended you",
    "Where does your partner live?",
    "What school does your partner attend?",
    "Is your friend legally authorized to work in the United States?",
    "Will your partner require visa sponsorship?",
    "Salary expectations of the person you are replacing",
    "Notice period of the person you are replacing",
    "Country where your recruiter is based",
    "GPA of the candidate who referred you",
    "What did your interviewer study?",
    "Name of the person who told you about us",
    "Which company does the person who referred you work for?",
    "Start date for your most recent internship",
    "Notice period for your apartment lease",
    "What are the salary expectations for your direct reports?",
    "Are you authorized to work as a proxy for your dependents?",
    "Tell us about the person who referred you. Email address?",
    "Phone\nBest number for your roommate",
    "Phone number for the recruiter",
    "LinkedIn URL of the person who referred you",
    "GitHub profile of your interviewer",
    "How did your friend hear about us?",
    "Notice period of your former boss",
    "Country of your recruiter",
    "Email of the recruiter you spoke with",
    "Full name of the person who referred you",
    "Phone number of the person who referred you",
    # Near-misses of wordings added in standard-wordings: a different degree, a different
    # age, a question that says more than the standard one, or sponsorship "in the country
    # where the job is open" (the stored answer is for the United States).
    "Graduate GPA: Please convert your GPA to a 4.0 scale. Select \"Not Applicable\" if you do not have a doctorate GPA",
    "Masters GPA: Please convert your GPA to a 4.0 scale. Select \"Not Applicable\" if you do not have a Masters GPA",
    "Doctorate GPA: Please convert your GPA to a 4.0 scale. Select \"Not Applicable\" if you do not have a doctorate GPA",
    "Do you now or will you in the future need employer sponsorship for a visa to work in the country where the job is open?",
    "Are you at least 18 years of age and a US citizen?",
    "Are you at least 21 years of age?",
    "What is your target start date for the program your friend joined?",
]

# These name another person in wording the denylist also catches; the allowlist must hold
# them too, and the new patterns must not reopen them.
HELD_NAMED = [
    "Will you now require immigration sponsorship by our company to attain or maintain employment eligibility for a previous role?",
    "Please indicate your friend's most recent GPA",
    "What is your friend's target start date?",
    "What is your manager's ideal start date in office?",
    "Do you now or will you in the future need employer sponsorship for a visa for your spouse to work in the country where the job is open?",
    "Will your manager now require immigration sponsorship by our company to attain or maintain employment eligibility",
    "Is your friend at least 18 years of age?",
]

# Standard wordings of the applicant's own question, as saved forms write them.
OWN = [
    ("Full Name*", "Jordan Quill"),
    ("Name", "Jordan Quill"),
    ("Email", T.EMAIL),
    ("Email Address *", T.EMAIL),
    ("Phone number", T.PHONE),
    ("Mobile phone (required)", T.PHONE),
    ("LinkedIn Profile", "https://linkedin.com/in/jordan-quill"),
    ("LinkedIn URL✱", "https://linkedin.com/in/jordan-quill"),
    ("GitHub URL", "https://github.com/jordanquill"),
    ("School", "Georgia Institute of Technology"),
    ("What university did you attend?✱", "Georgia Institute of Technology"),
    ("Degree", "B.S. Computer Science"),
    ("What was your major field of study?✱", "Computer Science"),
    ("GPA", "3.8"),
    ("Cumulative GPA", "3.8"),
    ("Where are you currently located?", "Atlanta, GA"),
    ("What is your current location?✱", "Atlanta, GA"),
    ("Location (City)*", "Atlanta, GA"),
    ("What country are you based in?*", "United States"),
    ("Current Company", "Acme"),
    ("Current/Most Recent Job Title", "Intern"),
    ("Earliest start date", "June 1, 2027"),
    ("When can you start a new role?", "June 1, 2027"),
    ("What is your official notice period?✱", "2 weeks"),
    ("Are you legally authorized to work in the United States?", "Yes"),
    ("Will you now or in the future require visa sponsorship?", "No"),
    ("Do you now, or will you in the future, require immigration sponsorship to work in the United States?*", "No"),
    ("Are you willing to relocate?", "Yes"),
    ("How did you hear about this opportunity?", "Company website"),
    ("How did you hear about us?*", "Company website"),
    # Wordings added in standard-wordings: the applicant's own start date, GPA and age
    # questions as forms write them.
    ("What is your target start date?", "June 1, 2027"),
    ("Ideal start date in office", "June 1, 2027"),
    ("Please indicate your most recent GPA", "3.8"),
    ("Are you at least 18 years of age?", "Yes"),
    ("Are you 18 years of age or older?", "Yes"),
    ("Are you over 18?", "Yes"),
    ("Are you over the age of 18?", "Yes"),
]


@pytest.fixture
def prefs(monkeypatch):
    T._prefs(monkeypatch)


def _filled(label, kind="text", options=()):
    _, passed = T.click_pass([T.field(label, kind, options)], T.lane_answers(STORED, T.POSTING))
    return [r.value for r in passed]


@pytest.mark.parametrize("label", HELD)
def test_denylist_does_not_name_these(label):
    assert not asks_about_someone_else(T.field(label))


@pytest.mark.parametrize("label", HELD)
def test_question_about_someone_else_is_held_back_unattended(prefs, label):
    assert _filled(label) == []


@pytest.mark.parametrize("label", HELD_NAMED)
def test_named_other_person_wording_stays_held(prefs, label):
    assert _filled(label) == []


@pytest.mark.parametrize("label,value", OWN)
def test_standard_applicant_wording_still_fills_unattended(prefs, label, value):
    assert _filled(label) == [value]


@pytest.mark.parametrize("label", HELD)
def test_press_send_lane_keeps_the_keyword_answer(prefs, label):
    """A person reads the page before sending, so the keyword fill is kept there."""
    keyed = [label for label in [label] if classify(T.field(label)) is not None]
    if not keyed:
        pytest.skip("no keyword names a key for this label")
    res = __import__("jobhunt.apply_assist.solve", fromlist=["resolve"]).resolve(
        [T.field(label)], T.lane_answers(STORED, T.POSTING), T.RESUME, None, "Acme", autoapply=False
    )
    assert res[0].semantic_key == classify(T.field(label))


def test_classify_whole_flags_the_recognized_question():
    from jobhunt.apply_assist import whole_question

    key, whole = whole_question.classify_whole(T.field("Email Address *"))
    assert (key, whole) == ("email", True)
    key, whole = whole_question.classify_whole(T.field("Phone number of the hiring manager"))
    assert key == "phone" and whole is False


def test_mapper_pick_is_not_a_whole_question_rule(prefs):
    """A key the LLM mapper chose for a label no rule recognizes is held back unattended."""
    from jobhunt.apply_assist import solve
    from jobhunt.apply_assist.mapper import fingerprint

    odd = T.field("Reach us by what number")
    res = solve.resolve(
        [odd], T.lane_answers(STORED, T.POSTING), T.RESUME, {fingerprint(odd): "phone"}, "Acme", autoapply=True,
    )
    assert res[0].action != "fill"
