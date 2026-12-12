"""Resolve scraped fields against stored answers: fill, upload, ask, or skip.

Pure decision logic — no browser interaction. The browser layer (a later
slice) executes each Resolution and reports back a FillOutcome.
"""

from __future__ import annotations

import dataclasses
import difflib
import re
from datetime import date

from jobhunt import eligibility
from jobhunt.apply_assist.keys import (
    CHECKBOX_TITLE_SEP,
    POSTING_DERIVED_KEYS,
    SENSITIVE_KEYS,
    YES_NO_KEYS,
    address_piece,
    allowed_keys_for,
    asks_where_you_are,
    classify,
    is_legal_name_label,
    label_matches_any_key,
    names_company_site,
    years_at_least,
)
from jobhunt.apply_assist import citizenship, self_id
from jobhunt.apply_assist import questions as custom_questions
from jobhunt.apply_assist.mapper import fingerprint
from jobhunt.apply_assist.schema import FieldSpec, Resolution
from jobhunt.apply_assist.whole_question import is_whole_question

_UNSUPPORTED_KINDS = {"unknown", "hidden"}
_CHOICE_KINDS = {"select", "radio"}

_DIGITS_RE = re.compile(r"\d")
_WHITESPACE_RE = re.compile(r"\s+")

# The reason a choice field is asked about when the stored value fits none of its
# options, or fits more than one. Every rule below uses it.
_NO_OPTION = "stored value matches 0 or >1 options"


# --- Consents are the student's ---------------------------------------------------------
#
# No rule here ticks or selects a consent, an acknowledgment, a certification, a signature,
# an arbitration agreement, a data-sharing permission or an SMS opt-in (or opt-out). Each is
# left on the form, so a required one parks the application for the student.


# What fill.py's menu rules "acknowledge" and "affirm" read (pick_option). No resolver rule
# asks for either, and the click gate refuses both: they exist for a human-approved fill.
# An option that assents: "Yes", "Yes, I understand", "I acknowledge", "Acknowledge".
_ACK_OPTION_RE = re.compile(
    r"^(?:yes\b|i\s+(?:acknowledge|agree|understand|accept|confirm|consent|have\s+read)"
    r"|acknowledg\w*|agree\w*|accept\w*|confirm\w*|consent\w*|understood)"
)
# An option that withholds the assent ("I do not agree").
_WITHHELD_RE = re.compile(
    r"\b(?:do\s+not|don'?t|does\s+not|doesn'?t|disagree\w*|decline\w*|refuse\w*"
    r"|withhold\w*|revoke\w*|opt(?:ed)?[\s-]*out)\b"
)


# A name box that is a signature: typing the name there agrees to or certifies something.
_SIGNATURE_LABEL_RE = re.compile(
    r"\b(?:signature|e[\s-]?sign\w*|sign\s+(?:here|below)|certify|certifies|attest\w*|i\s+agree"
    r"|you\s+agree|acknowledg\w*|consent\w*|by\s+(?:typing|entering|signing))\b"
)


# --- Demographic questions (the unattended lane only) ----------------------------------
#
# 2026-10-24: a REQUIRED gender, race, veteran or disability question is
# answered with its decline option; an OPTIONAL one is left blank; a required one
# with no decline option is theirs to answer. Pronouns stay theirs, and so does every
# demographic checkbox, and so does every one of these questions in the assist lane.
# A decline option is recognized by what it says it declines to do ("Decline to
# self-identify", "I don't wish to answer", "Prefer not to say"); a substantive
# option ("I am not a protected veteran") never is.

_DEMOGRAPHIC_KEYS = frozenset(
    {"gender", "race_ethnicity", "veteran_status", "disability_status"}
)

_DECLINE_VERB = (
    r"(?:answer|disclose|say|identify|self[\s-]*identify|respond|state|provide|specify"
    r"|share|report|reply)"
)
_DECLINE_OPTION_RE = re.compile(
    r"\bdeclin(?:e[sd]?|ing)\s+to\s+" + _DECLINE_VERB
    + r"|\b(?:do\s+not|don't)\s+(?:wish|want|choose)\s+to\s+" + _DECLINE_VERB
    + r"|\b(?:prefer|choose|elect)\s+not\s+to\s+" + _DECLINE_VERB
    + r"|\brather\s+not\s+" + _DECLINE_VERB
)  # fmt: skip


# What a hidden-menu demographic answer is called until fill.py reads the real option.
_DECLINE_PLACEHOLDER = "Decline to self-identify"


def _decline_demographic(field: FieldSpec, key: str) -> Resolution:
    """The unattended lane's answer to a demographic question (see above)."""
    if not field.required:
        return Resolution(
            field, key, "skip", reason="optional demographic question — left blank"
        )
    if field.kind not in _CHOICE_KINDS:
        # A react-select hides its options until it is open, so there is no
        # decline option to point at from here. A one-line box (kind "text") may be
        # one: fill.py opens the menu, reads it, and commits the single option
        # pick_option("decline") names; a box that is no menu fails and is asked.
        # Any other kind (textarea, file, ...) is theirs to answer.
        if field.kind == "text":
            return Resolution(
                field, key, "fill", value=_DECLINE_PLACEHOLDER, option_rule="decline"
            )
        return Resolution(
            field, key, "ask", reason="sensitive — answer by hand (options not visible)"
        )
    declines = [o for o in field.options if _DECLINE_OPTION_RE.search(_plain(o))]
    if len(declines) == 1:
        return Resolution(field, key, "fill", value=declines[0])
    why = "no decline option" if not declines else "several decline options"
    return Resolution(field, key, "ask", reason=f"sensitive — answer by hand ({why})")


# --- Standard factual questions (the unattended lane only) -------------------------------
#
# Company questions no stored key covers that a stored fact still settles: which country
# they live in, whether they are based in the cities a posting lists, and whether their
# bachelor's is finished. Each reads the label only, runs only for a field
# classify() named nothing for, and a question addressed to an AI or language model
# is never answered (_AI_ADDRESSED_RE), nor a field of any other kind than a list,
# a radio group or a one-line box (a textarea is prose; a checkbox is never ticked
# here). A one-line box is a react-select as often as not, so each answer is a rule
# fill.py applies to the open menu (a box that is no menu takes the plain word).

_AI_ADDRESSED_RE = re.compile(
    r"\b(?:ai|a\.i\.|llm|llms|large\s+language\s+models?|language\s+models?"
    r"|chat\s*gpt|gpt|chatbot|artificial\s+intelligence)\b"
)
_ANSWER_KINDS = frozenset({"select", "radio", "text"})
_BASED_IN_RE = re.compile(
    r"\bare\s+you\s+(?:currently\s+|now\s+)?(?:based|located|living|residing)\s+in\s+"
    r"(?P<places>[^?.:;(\n]+)"
)
# "What country do you currently reside in?": which country they live in, answered with
# the stored country. Not a country they would work in, move to or holds a passport of.
_RESIDENCE_COUNTRY_RE = re.compile(
    r"\b(?:what|which)\s+country\s+(?:do\s+you|are\s+you)\s+(?:currently\s+|now\s+"
    r"|presently\s+)?(?:reside|residing|live|living|located|based)\s+in\b"
)
_BASED_IN_CUT_RE = re.compile(
    r"\s+(?:today|right\s+now|at\s+(?:the\s+)?(?:moment|present|this\s+time)"
    r"|as\s+of\s+\w+|currently|now)\s*$"
)
_BACHELOR_GRADUATED_RE = re.compile(
    r"\bhave\s+you\s+(?:already\s+|yet\s+)?(?:graduated|completed|earned|finished"
    r"|received|obtained)\b[^?]*\bbachelor"
)
# A place that is no city: a country, a state, or a catch-all. A list naming one asks
# something wider than the cities, which only the candidate can read.
_NOT_A_CITY_RE = re.compile(
    r"\b(?:united\s+states|u\.?s\.?a?|america|canada|uk|united\s+kingdom|remote"
    r"|anywhere|country|state|region|area|within|commut\w*)\b"
)
_MONTHS = (
    "jan feb mar apr may jun jul aug sep oct nov dec".split()
)
_MONTH_YEAR_RE = re.compile(
    r"\b(" + "|".join(_MONTHS) + r")[a-z]*\.?\s+(20\d\d)\b", re.IGNORECASE
)
_YEAR_RE = re.compile(r"\b(20\d\d)\b")
def _stored_city(answers: dict[str, str]) -> str:
    """The stored city: address_city, else the first part of the stored location
    ("Atlanta, GA - open to relocation" is "Atlanta")."""
    city = str(answers.get("address_city") or "").strip()
    if not city:
        location = str(answers.get("location") or "").strip()
        city = re.split(r"\s*[,\u2014\u2013]\s*|\s+-\s+", location)[0].strip()
    return city


def _places_listed(text: str) -> list[str]:
    """The places a "Are you currently based in X or Y today?" label lists."""
    found = _BASED_IN_RE.search(text)
    if found is None:
        return []
    places = _BASED_IN_CUT_RE.sub("", found.group("places").strip())
    places = re.sub(r"\b(?:the|either|one\s+of)\b", " ", places)
    parts = re.split(r"\s*(?:,|/|&|\bor\b|\band\b)\s*", places)
    return [" ".join(part.split()) for part in parts if part.strip()]


def _based_in_answer(field: FieldSpec, text: str, answers: dict[str, str]):
    """Yes when the stored city is one of the cities listed, else No; asked when the list is
    no list of cities, or lists New York while the stored city is elsewhere in that state (a
    borough is New York too)."""
    places = _places_listed(text)
    city = _stored_city(answers)
    if not places or not city or any(
        len(place.split()) > 3
        or _NOT_A_CITY_RE.search(place)
        or (_state_code(place) and place != "new york")  # New York is a city too
        for place in places
    ):
        return None
    listed = {_plain(place) for place in places}
    if (
        _plain(city) not in listed
        and any(_NYC_PLACE_RE.search(place) for place in listed)
        and _state_code(str(answers.get("address_state") or "")) in (None, "ny")
    ):
        return None
    answer = "Yes" if _plain(city) in listed else "No"
    return _picked(field, "based_in", answer, "first_unique_equal", [answer])


def _graduated(degree: str, today: date) -> bool | None:
    """Whether the stored degree line's graduation date ("... Dec 2026") has passed:
    True, False, or None when the line gives no date (or only this year)."""
    found = _MONTH_YEAR_RE.search(degree)
    if found:
        month = _MONTHS.index(found.group(1).lower()[:3]) + 1
        return (int(found.group(2)), month) < (today.year, today.month)
    years = _YEAR_RE.findall(degree)
    if len(years) == 1 and int(years[0]) != today.year:
        return int(years[0]) < today.year
    return None


def _autoapply_question(field: FieldSpec, answers: dict[str, str]) -> Resolution | None:
    """The answer to one of the standard questions above, or None when the field is
    none of them (the caller then asks about it, as it always did)."""
    if field.kind not in _ANSWER_KINDS:
        return None
    text = _plain(f"{field.label} {field.placeholder}")
    if not text or _AI_ADDRESSED_RE.search(text):
        return None
    if _RESIDENCE_COUNTRY_RE.search(text):
        country = str(answers.get("country") or "").strip()
        if not country:
            return None
        return _picked(field, "residence_country", country, "country", [country])
    if _BASED_IN_RE.search(text):
        return _based_in_answer(field, text, answers)
    if _BACHELOR_GRADUATED_RE.search(text):
        degree = str(answers.get("degree") or "")
        if not _BACHELOR_RE.match(_plain(degree)):
            return None
        done = _graduated(degree, date.today())
        if done is None:
            return None
        answer = "Yes" if done else "No"
        return _picked(field, "degree_completed", answer, "first_unique_equal", [answer])
    return None

# --- Factual answers (the unattended lane only) -----------------------------------------
#
# Each rule below answers a question classify() names nothing for, from the student's
# standing answers, their stored profile (application_answers) or the tracker (via
# posting_answers). A rule only reads the label's wording; the answer is a stored or derived
# value that is absent when unknown (and the field is then asked). No rule returns an answer
# of its own. Never here: a consent, a demographic question, the AI policy, an essay, or a
# fact no source holds. In the click lane apply_assist/provenance.py also has to agree.

def _standing() -> eligibility.StandingAnswers:
    """The candidate's standing answers: the [standing_answers] table of the active
    search preferences (data/search-preferences.local.toml, else the template). Every
    rule reads this at call time and answers only from a value that is set; an unset value
    means the rule does not answer and the field is asked (fail closed)."""
    return eligibility.user_preferences().standing_answers


# Tools a yes/no skill question may name. The answer is Yes only when every tool the label
# names is one the master resume names too (posting_answers builds "resume_skills").
SKILL_VOCAB = (
    "sql", "python", "excel", "pandas", "tableau", "power bi", "salesforce", "hubspot",
    "postgres", "javascript", "typescript", "java", "looker", "snowflake", "dbt", "airflow",
    "spark", "vba", "matlab", "bloomberg", "jira", "gong",
)  # fmt: skip
_MONTH_NAMES = (
    "January February March April May June July August September October November December"
).split()

_GENERIC_US_RE = re.compile(
    r"\b(?:(?:for|at|with)\s+us|our\s+(?:company|organi[sz]ation)|(?:this|the)\s+company)\b"
)
_TRAVEL_RE = re.compile(r"\btravel\w*\b")
_TRAVEL_PERCENT_RE = re.compile(r"(\d+)\s*(?:%|percent\b)")
_TRAVEL_LIMITS_RE = re.compile(r"\b(?:restrictions?|limitations?|constraints?|concerns?)\b")
_TRAVEL_SHARE_RE = re.compile(
    r"\b(?:what|how\s+much)\b[^.?]{0,40}\b(?:percent\w*|%|share|amount|portion|time)\b"
)
_TRAVEL_WILLING_RE = re.compile(
    r"\b(?:willing|able|comfortable|open|ok|okay|fine|available|can\s+you|ready)\b"
)
_WORKING_LOCATION_RE = re.compile(
    r"\bworking\s+location\b[^.]{0,60}\bcity\b|\bcity\b[^.?]{0,30}\bstate\b[^.?]{0,40}"
    r"\b(?:work|working)\b|\bfrom\s+where\s+do\s+you\s+intend\s+to\s+work\b"
)
_SPORTS_RE = re.compile(
    r"\b(?:team\s+)?sports?\b[^.?]{0,60}\b(?:play(?:ed)?|particip\w*)\b"
    r"|\b(?:play(?:ed)?|particip\w*)\b[^.?]{0,40}\b(?:team\s+)?sports?\b|\bathletics?\b"
)
_SCHOOL_LEVEL_RE = re.compile(r"\b(?:high\s+school|college|university|school)\b")
_START_TEXT_RE = re.compile(
    r"\b(?:earliest|soonest)\b[^.?]{0,60}\bstart\b|\bwhen\s+(?:can|could|would)\s+you\s+"
    r"(?:start|begin|join)\b|\bearliest\s+(?:start\s+)?date\b"
)
_START_BY_RE = re.compile(r"\b(?:able|available|ready|free)\s+to\s+(?:start|begin|join)\b")
_START_NOT_RE = re.compile(
    r"\b(?:before|prior|earlier|after|later|at\s+least|within|sooner|immediately)\b"
)
# "Have you worked at or applied to X?" asks both: the second clause leads with "or", so each
# regex reads either lead. Without it a both-question matched one regex only and was
# answered from that source alone (No from the tracker while the resume held the job).
_PRIOR_LEAD = (
    r"(?:\b(?:have|did)\s+you|\bor)\s+(?:ever\s+|previously\s+|already\s+|before\s+)?"
)
_WORKED_RE = re.compile(
    _PRIOR_LEAD + r"(?:worked|work"
    r"|been\s+employed|interned|been\s+an?\s+(?:employee|intern|contractor))\s+(?:at|for|with)\b"
)
_APPLIED_RE = re.compile(
    _PRIOR_LEAD + r"(?:applied|filed\s+an?\s+application|submitted\s+an?\s+application)\b"
)
# "Are you currently located in (NYC)?", also "...located in and able to work in our NYC
# office": No, they live elsewhere (2026-10-27; standing working_location). Only a
# question whose place is New York alone (a list of cities is based_in's), or the "and able
# to work" compound over a label that names it, is this. A question that offers relocating, another city (Atlanta is their own
# metro) or a distance ("near", "within an hour") is not.
_LIVES_IN_RE = re.compile(
    r"\b(?:are\s+you\s+(?:currently\s+|now\s+)?(?:located|living|based|residing)"
    r"|do\s+you\s+(?:currently\s+|now\s+)?(?:live|reside))\s+in\b"
)
_NYC_PLACE_RE = re.compile(r"\b(?:nyc|new\s+york|manhattan|brooklyn)\b")
_LIVES_IN_TAIL_RE = re.compile(
    r"^(?:(?:the\s+)?(?:nyc|new\s+york|manhattan|brooklyn)(?:\s+(?:city|area|metro(?:politan)?"
    r"(?:\s+area)?))?\s*(?:today|now|right\s+now)?\s*(?:[?.!]|$)|and\s+(?:able|available)\b)"
)
_LIVES_IN_NOT_RE = re.compile(
    r"\b(?:relocat\w*|willing|open\s+to|mov(?:e|ing)|commut\w*|within|near|nearby|hour"
    r"|minutes?|miles?|plan\w*|will\s+you|would\s+you)\b"
)
# "Who is your current or most recent employer?" / "What is your current or more recent job
# title?": a text box about their own present role (standing current_employer, current_title).
_RECENT_ROLE_LEAD = (
    r"^(?:(?:who|what)\s+is\s+|what['’]s\s+|please\s+(?:enter|provide|state|list)\s+|enter\s+)?"
    r"your\s+(?:current|present|latest|(?:most|more)\s+recent|last)"
    r"(?:\s+(?:or|and|/)\s+(?:current|present|latest|previous|last|(?:most|more)\s+recent))?\s+"
)
_RECENT_EMPLOYER_RE = re.compile(
    _RECENT_ROLE_LEAD + r"(?:employer|company|organi[sz]ation)(?:\s+name)?\s*(?:[?.:!]|$)"
)
_RECENT_TITLE_RE = re.compile(
    _RECENT_ROLE_LEAD + r"(?:job\s+title|title|position|role)\s*(?:[?.:!]|$)"
)
# "Are you over 18 / at least 18 years of age / 18 or older?": the stored over_18 (the candidate,
# 2026-10-27: Yes, they are 21). Only a question about the age alone, or with the proof-of-age
# rider ("... and have the ability to furnish proof if hired"); any other condition is asked.
_OVER_18_RE = re.compile(
    r"^(?:are|is)\s+you\s+(?:currently\s+)?(?:"
    r"(?:over|older\s+than|at\s+least|above)\s+(?:the\s+age\s+of\s+)?(?:18|eighteen)"
    r"(?:\s+years?(?:\s+of\s+age|\s+old)?)?(?:\s+or\s+(?:older|over|above))?"
    r"|(?:18|eighteen)(?:\s+years?(?:\s+of\s+age|\s+old)?)?\s+or\s+(?:older|over|above)"
    r"|(?:18|eighteen)\s*\+)"
    r"(?:\s+and\s+(?:have|has)\s+the\s+ability\s+to\s+(?:furnish|provide|show)\s+proof"
    r"(?:\s+of\s+age)?(?:\s+if\s+(?:hired|offered|selected))?)?"
    r"\s*(?:[?.!]|$)"
)
_REFERRAL_FOLLOWUP_RE = re.compile(
    r"\bif\b[^.?]{0,40}\breferr\w*\b[^.?]{0,40}\b(?:selected|chose|chosen|checked)\b"
)
_RECONFIRM_SCHOOL_RE = re.compile(
    r"\bre[\s-]?confirm\s+the\s+(?:university|school|college)\b"
)
_RECONFIRM_GRADUATION_RE = re.compile(
    r"\bre[\s-]?confirm\s+your\s+(?:expected\s+)?graduation\s+date\b"
)
_EDU_DATE_FIELD_RE = re.compile(r"^(start|end)\s+date(?:\s*[-:(]?\s*(month|year))?\)?$")
_EDU_SECTION_RE = re.compile(
    r"^(?:school|university|college|degree|discipline|field\s+of\s+study|major)\b"
)
_WORK_SECTION_RE = re.compile(
    r"^(?:company|employer|job\s+title|title|position|role|organi[sz]ation)\b"
)


def _clean_text(text: str) -> str:
    """A label for the rules above: plain, without the required marks."""
    return " ".join(_plain(text).replace("*", " ").replace("✱", " ").split())


def _month_year(value: object) -> tuple[int, int] | None:
    """(year, month) of the first "Mon YYYY" in `value`; None when it holds none."""
    found = _MONTH_YEAR_RE.search(str(value or ""))
    if not found:
        return None
    return int(found.group(2)), _MONTHS.index(found.group(1).lower()[:3]) + 1


def _graduation_month_year(answers: dict[str, str]) -> tuple[int, int] | None:
    """(year, month) of the stored degree line's graduation ("... Dec 2026"); None when
    the line holds no month and year; then the setup's own `graduation = "YYYY-MM"`
    ([standing_answers]), the same date the job search windows on."""
    found = _month_year(answers.get("degree"))
    if found is not None:
        return found
    setup = re.fullmatch(r"\s*(\d{4})-(\d{2})\s*", _standing().graduation)
    if setup and 1 <= int(setup.group(2)) <= 12:
        return int(setup.group(1)), int(setup.group(2))
    return None


def _graduation_passed(answers: dict[str, str]) -> bool | None:
    """Whether the known graduation month is before this month; None when none is known."""
    found = _graduation_month_year(answers)
    if found is None:
        return None
    today = date.today()
    return found < (today.year, today.month)


def _pursuing_bachelor_only(answers: dict[str, str]) -> bool:
    """Whether setup says the degree in progress is a bachelor's (so there is no master's
    or doctorate to report)."""
    return _standing().degree_level == "bachelor" or bool(
        _BACHELOR_RE.match(_plain(str(answers.get("degree") or "")))
    )


def education_date_fields(fields: list[FieldSpec]) -> dict[int, tuple[str, str | None]]:
    """The positions of the "Start date month / End date year" boxes that sit in an
    education block, as {index: (edge, part)}. A date box is education's when the nearest
    school, degree or discipline box before it comes before any company, employer or
    title box; anything else (a job's dates, a lone date) is not."""
    cleaned = [_clean_text(f"{f.label}") for f in fields]
    found: dict[int, tuple[str, str | None]] = {}
    for index, label in enumerate(cleaned):
        match = _EDU_DATE_FIELD_RE.match(label)
        if match is None:
            continue
        for back in range(index - 1, max(-1, index - 9), -1):
            if _EDU_DATE_FIELD_RE.match(cleaned[back]):
                continue
            if _EDU_SECTION_RE.match(cleaned[back]):
                found[index] = (match.group(1), match.group(2))
                break
            if _WORK_SECTION_RE.match(cleaned[back]):
                break
    return found


_INTERNSHIP_START_RE = re.compile(
    r"\b(?:internship|intern|co[\s-]?op)\b[^?]{0,30}\bstart(?:ing)?\s+(?:date|term|period)\b"
)
_GRAD_DATE_ASKED_RE = re.compile(r"\bgraduation\s+(?:date|month|year|term)\b|\bdate\s+of\s+graduation\b")
_UNDERGRAD_LEVEL_RE = re.compile(r"\bbachelor|\bundergrad|\bb\.?[sa]\.?\b")
_GRAD_LEVEL_RE = re.compile(
    r"\bmaster|\bdoctor|\bphd\b|\bph\.d|\bmba\b|\bpost[\s-]?grad|\bgraduate\s+(?:degree|program|school)"
    r"|(?<!under)\bgrad\b|(?<!under)\bgraduate\b|\bprofessional\b|\bjd\b"
)
_HIGHEST_EDUCATION_RE = re.compile(
    r"\bhighest\s+(?:level\s+of\s+)?(?:education|educational|degree)\b"
)


def _level_not_applicable(field: FieldSpec, key: str, answers: dict[str, str]) -> Resolution:
    """"Not Applicable" for a master's or doctorate question when setup says the degree in
    progress is a bachelor's, and the menu has that option; otherwise asked."""
    if _pursuing_bachelor_only(answers):
        return _picked(field, key, "Not Applicable", "not_applicable", ["Not Applicable"]) if (
            not _is_choice(field) or pick_option("not_applicable", [], field.options)
        ) else Resolution(field, key, "ask", reason=_NO_OPTION)
    return Resolution(field, key, "ask", reason="no stored answer for a graduate degree")


def _education_level_answer(
    field: FieldSpec, text: str, answers: dict[str, str]
) -> Resolution | None:
    """Questions about the education level and its dates, from the setup's own facts:
    "Select your anticipated bachelor's degree graduation date" (the stored graduation,
    spelled as the menu does), the same question for a master's or doctorate ("Not
    Applicable" when the student is pursuing a bachelor's and the menu has it), and "What
    is your highest level of education completed?" (the bachelor's only once the
    graduation month has passed; a current student is asked)."""
    if field.kind not in _CHOICE_KINDS and field.kind != "text":
        return None
    if _GRAD_DATE_ASKED_RE.search(text):
        undergrad = _UNDERGRAD_LEVEL_RE.search(text) is not None
        graduate = _GRAD_LEVEL_RE.search(text) is not None
        if undergrad == graduate:
            return None  # names neither level, or both: asked
        if graduate:
            return _level_not_applicable(field, "graduation_date", answers)
        found = _graduation_month_year(answers)
        if found is None or not _pursuing_bachelor_only(answers):
            return None
        year, month = found
        return _picked(
            field, "graduation_date", f"{month:02d}/{year}", "grad_month_year", [str(year), str(month)]
        )
    if _HIGHEST_EDUCATION_RE.search(text) and _graduation_passed(answers) is True:
        if not _pursuing_bachelor_only(answers):
            return None
        stored = str(answers.get("degree") or "Bachelor's")
        return _picked(field, "degree_completed", stored, "degree_bachelor", [stored])
    return None


def _education_date_answer(
    field: FieldSpec, edge: str, part: str | None, answers: dict[str, str]
) -> Resolution | None:
    """The start or end month or year of the degree. The end is read off the stored degree
    line ("... Dec 2026"); the start off the stored education_start ("August 2024", the candidate,
    2026-10-27). A lone date box has no known format, and a missing or unreadable source
    leaves the box asked."""
    if part is None:
        return None
    found = (
        _graduation_month_year(answers)
        if edge == "end"
        else _month_year(answers.get("education_start"))
    )
    if found is None:
        return None
    year, month = found
    if part == "year":
        return _picked(
            field, f"education_{edge}_year", str(year), "first_unique_equal", [str(year)]
        )
    name = _MONTH_NAMES[month - 1]
    return _picked(
        field,
        f"education_{edge}_month",
        name,
        "first_unique_equal",
        [name, name[:3], str(month), f"{month:02d}"],
    )


def _affirm(field: FieldSpec, key: str) -> Resolution:
    """The Yes option, for a rule that has the student's own value saying yes."""
    return _picked(field, key, "Yes", "yes_no", ["Yes"])


def _names_company_or_us(text: str, company: str | None) -> bool:
    if _GENERIC_US_RE.search(text):
        return True
    # A tracker company name can carry a marker ("🔥 DoorDash"): compare the words only.
    name = " ".join(re.findall(r"\w+", _plain(company or "")))
    words = {name, name.split()[0]} if name else set()
    return any(w and re.search(rf"\b{re.escape(w)}\b", text) for w in words)


def _prior_answer(text: str, answers: dict[str, str]) -> str | None:
    """"Yes" or "No" to "have you worked at / applied to <the company> before": from the
    master resume (worked_here) and the tracker (applied_before), which posting_answers
    reads. A question that asks both is Yes when either is Yes and No when both are No.
    None when the label asks neither or a source is missing (the field is asked)."""
    asked = [
        str(answers.get(key) or "").strip().casefold()
        for key, pattern in (("worked_here", _WORKED_RE), ("applied_before", _APPLIED_RE))
        if pattern.search(text)
    ]
    if not asked or any(a not in ("yes", "no") for a in asked):
        return None
    return "Yes" if "yes" in asked else "No"


def _yes_no_stored(field: FieldSpec, key: str, stored: str) -> Resolution | None:
    word = stored.strip().casefold()
    if word not in ("yes", "no"):
        return None
    answer = word.capitalize()
    return _picked(field, key, answer, "yes_no", [answer])


def _start_availability(field: FieldSpec, text: str) -> Resolution | None:
    """"Are you able to start in September 2026?": No when the month named is before their
    earliest start (standing earliest_start), Yes when it is that month or later. A before/after
    bound or a question with no month and year is asked."""
    asked = _START_BY_RE.search(text)
    if not asked or _START_NOT_RE.search(text) or _standing().earliest_start is None:
        return None
    found = _MONTH_YEAR_RE.search(text[asked.end():])
    if not found:
        return None
    month = _MONTHS.index(found.group(1).lower()[:3]) + 1
    wanted = (int(found.group(2)), month)
    earliest = _standing().earliest_start
    if earliest is None:
        return None
    answer = "Yes" if wanted >= (earliest.year, earliest.month) else "No"
    return _picked(field, "start_availability", answer, "yes_no", [answer])


# "Are you seeking a Summer internship?" / "Are you applying for a Fall co-op?": the named
# term and kind are compared with the stored search settings `terms` and `seeking`. A label
# with a year, a second term or any other wording is not this question and is asked.
_SEEKING_TERM_RE = re.compile(
    r"^(?:are|will) you (?:currently )?(?:seeking|applying (?:for|to)|looking for|interested in)"
    r" (?:an? )?(?P<term>summer|fall|autumn|spring|winter) (?P<kind>internship|co-?op)\s*[?.]?$"
)


def derive_seeking_term(term: str, terms: tuple[str, ...], seeking: tuple[str, ...]) -> str | None:
    """Yes only when `term` is in the stored `terms` and internship (a co-op is one) is in
    `seeking`; No only when `terms` is set and leaves `term` out; None (asked) otherwise."""
    if not terms:
        return None
    if term not in terms:
        return "No"
    return "Yes" if "internship" in seeking else None


def _seeking_term_answer(field: FieldSpec, text: str) -> Resolution | None:
    found = _SEEKING_TERM_RE.match(text)
    if not found:
        return None
    prefs = eligibility.user_preferences()
    term = "fall" if found.group("term") == "autumn" else found.group("term")
    answer = derive_seeking_term(term, tuple(prefs.terms), tuple(prefs.seeking))
    if answer is None:
        return None
    return _picked(field, "seeking_term", answer, "yes_no", [answer])


def _lives_in_nyc_answer(field: FieldSpec, text: str, answers: dict[str, str]) -> Resolution | None:
    """No to "are you currently located in NYC", from the stored city and state. None when
    the label offers relocation, names no New York place, or asks about another place, and
    when the stored state is New York or unknown (a borough or suburb may be the city)."""
    found = _LIVES_IN_RE.search(text)
    if not found or _LIVES_IN_NOT_RE.search(text) or not _NYC_PLACE_RE.search(text):
        return None
    if not _LIVES_IN_TAIL_RE.match(text[found.end():].strip()):
        return None
    city = _plain(_stored_city(answers))
    state = _state_code(str(answers.get("address_state") or ""))
    if not city or _NYC_PLACE_RE.search(city) or state in (None, "ny"):
        return None
    return _picked(field, "currently_in_nyc", "No", "yes_no", ["No"])


# "Have you worked at a startup?" / "Have you ever worked at a Series A-C / early-stage
# company?": Yes (2026-10-27: the candidate co-founded a venture and the facts file states "founder
# experience", facts.local.md). Only the plain have-you-worked question about a startup, an
# early-stage or a Series A-D company is this: whatever else the label adds (a count, a
# domain, a name or funding amount, a time window, "currently") leaves a word behind in
# _STARTUP_LEFTOVER_RE and the question is asked.
_STARTUP_WORKED_RE = re.compile(
    r"^(?:have|did)\s+you\s+(?:ever\s+|previously\s+)?(?:worked|work|been\s+employed)\s+"
    r"(?:at|for|in|with)\s+(?P<what>[^?.!]{1,70}?)\s*[?.!]?$"
)
# A Series mention alone is not enough: the candidate's venture never raised a round, so only "startup" or
# "early-stage" (alone or beside a Series) makes the question this one.
_STARTUP_TERM_RE = re.compile(r"\bstart[\s-]?ups?\b|\bearly[\s-]stage\b")
_STARTUP_LEFTOVER_RE = re.compile(
    r"\b(?:an?|any|or|and|to|early|seed|growth|stage|series|b|c|d|start|ups?|startups?"
    r"|compan(?:y|ies)|firms?|before|previously|venture|backed|funded)\b|[-\u2013/,&]"
)


def _startup_answer(field: FieldSpec, text: str) -> Resolution | None:
    # Answers Yes only when the candidate's standing founder_experience is true; unset or
    # false is not an answer, the field is asked.
    if _standing().founder_experience is not True:
        return None
    found = _STARTUP_WORKED_RE.match(text)
    if found is None:
        return None
    what = found.group("what")
    if not _STARTUP_TERM_RE.search(what) or _STARTUP_LEFTOVER_RE.sub(" ", what).strip():
        return None
    return _affirm(field, "startup_experience")


# "If you have a college degree, what institution(s) did you graduate from?" (a text box) and
# "Which university are you currently attending or did you last attend?" (a list): the stored school
# (standing school, education_text). They have not graduated, so the graduate-from question is
# answered only when it is conditional on holding a degree, and then with the "expected" text;
# a list is answered only with its one option for that school, never "Other" (pick_option
# "school"). A bare "which school did you graduate from?" is asked.
_SCHOOL_NOUN = r"(?:institutions?|schools?|colleges?|universit(?:y|ies))(?:\(s\))?"
_GRADUATED_FROM_RE = re.compile(
    r"^if\s+you\s+(?:have|hold|earned|received)\s+an?\s+(?:college|university|bachelor'?s?"
    r"|undergraduate|four[\s-]year)\s+degree\s*[,:]?\s*(?:what|which)\s+" + _SCHOOL_NOUN
    + r"\s+did\s+you\s+graduate\s+from\s*[?.!]?$"
)
_ATTENDING_RE = re.compile(
    r"^(?:which|what)\s+" + _SCHOOL_NOUN + r"\s+(?:are\s+you|do\s+you)\s+currently\s+"
    r"attend\w*\b"
)


def _school_option_re() -> re.Pattern[str] | None:
    """Matches a list option naming the standing school or one of its school_aliases
    (whole words, case-folded); None when no school is set."""
    standing = _standing()
    names = [n for n in (standing.school, *standing.school_aliases) if n.strip()]
    if not names:
        return None
    words = [r"\s+".join(re.escape(w) for w in _plain(n).split()) for n in names]
    return re.compile(r"\b(?:" + "|".join(sorted(words, key=len, reverse=True)) + r")\b")


def _education_school_answer(field: FieldSpec, text: str) -> Resolution | None:
    standing = _standing()
    if field.kind == "text" and _GRADUATED_FROM_RE.match(text):
        if not standing.education_text:
            return None
        return Resolution(field, "school", "fill", value=standing.education_text)
    if _ATTENDING_RE.match(text):
        if not standing.school:
            return None
        return _picked(field, "school", standing.school, "school", [])
    return None


# "Are you a resident of California?": the stored state (address_state) against the state asked.
# Only a single state after "resident of" is this: a country, two states or a longer clause is
# asked, as are "Will you relocate to California?" and "California residents: read this".
_STATE_RESIDENT_RE = re.compile(
    r"^(?:are|is)\s+you\s+(?:currently\s+)?(?:an?\s+)?(?:legal\s+)?resident\s+of\s+"
    r"(?:the\s+state\s+of\s+)?(?P<state>[a-z][a-z .]*?)\s*[?.!]?$"
)


def _state_resident_answer(
    field: FieldSpec, text: str, answers: dict[str, str]
) -> Resolution | None:
    found = _STATE_RESIDENT_RE.match(text)
    if found is None:
        return None
    asked = _state_code(found.group("state"))
    stored = _state_code(str(answers.get("address_state") or ""))
    if asked is None or stored is None:
        return None
    answer = "Yes" if asked == stored else "No"
    return _picked(field, "state_resident", answer, "yes_no", [answer])


def _factual_question(
    field: FieldSpec,
    answers: dict[str, str],
    company: str | None,
    education: tuple[str, str | None] | None = None,
) -> Resolution | None:
    """The answer to a question of the kinds above, or None when the field is none of them
    (the caller then asks about it, as it always did)."""
    if field.kind not in _ANSWER_KINDS and field.kind not in ("textarea", "number"):
        return None
    text = _clean_text(f"{field.label} {field.placeholder}")
    if not text or _AI_ADDRESSED_RE.search(text):
        return None
    if education is not None:
        return _education_date_answer(field, education[0], education[1], answers)
    if field.kind == "number":
        return None  # a number box is only ever an education year, above
    # Two prose-looking boxes take a one-line fact; a textarea is nothing else here.
    if _SPORTS_RE.search(text) and _SCHOOL_LEVEL_RE.search(text) and _standing().sports:
        return Resolution(field, "sports", "fill", value=_standing().sports)
    if field.kind == "textarea":
        return None
    if _REFERRAL_FOLLOWUP_RE.search(text):
        return Resolution(
            field,
            "referral_name",
            "skip",
            reason="follow-up to an employee referral that was not chosen: left blank",
        )
    if _RECONFIRM_SCHOOL_RE.search(text):
        school = str(answers.get("school") or "").strip()
        return _picked(field, "school", school, "first_unique_equal", [school]) if school else None
    if _RECONFIRM_GRADUATION_RE.search(text):
        graduation = _graduation_month_year(answers)
        if graduation is None:
            return None
        year, month = graduation
        name = _MONTH_NAMES[month - 1]
        return _picked(
            field,
            "graduation_date",
            f"{name} {year}",
            "first_unique_equal",
            [f"{name} {year}", f"{name[:3]} {year}", f"{month}/{year}", f"{month:02d}/{year}"],
        )
    resolution = _education_level_answer(field, text, answers)
    if resolution is not None:
        return resolution
    resolution = _startup_answer(field, text) or _education_school_answer(field, text)
    if resolution is not None:
        return resolution
    resolution = _state_resident_answer(field, text, answers)
    if resolution is not None:
        return resolution
    resolution = _lives_in_nyc_answer(field, text, answers)
    if resolution is not None:
        return resolution
    travel_max = _standing().travel_percent
    if travel_max is not None and _TRAVEL_RE.search(text):
        percent = _TRAVEL_PERCENT_RE.search(text)
        if _TRAVEL_LIMITS_RE.search(text) and field.kind == "text":
            return Resolution(
                field,
                "travel",
                "fill",
                value=f"I can travel up to {travel_max}% of the time.",
            )
        if _TRAVEL_SHARE_RE.search(text) and field.kind == "text":
            return Resolution(field, "travel", "fill", value=f"{travel_max}%")
        # Only a stated share within their limit: "willing to travel?" alone could mean
        # any amount.
        if (
            _TRAVEL_WILLING_RE.search(text)
            and percent is not None
            and int(percent.group(1)) <= travel_max
        ):
            return _affirm(field, "travel")
    standing = _standing()
    if field.kind == "text" and standing.working_location and _WORKING_LOCATION_RE.search(text):
        return Resolution(field, "working_location", "fill", value=standing.working_location)
    if field.kind == "text" and standing.earliest_start and _START_TEXT_RE.search(text):
        return Resolution(field, "earliest_start", "fill", value=standing.earliest_start_text)
    resolution = _start_availability(field, text)
    if resolution is not None:
        return resolution
    resolution = _seeking_term_answer(field, text)
    if resolution is not None:
        return resolution
    if _names_company_or_us(text, company):
        prior = _prior_answer(text, answers)
        if prior is not None:
            return _yes_no_stored(field, "prior_application", prior)
    if field.kind == "text" and standing.current_employer and _RECENT_EMPLOYER_RE.match(text):
        return Resolution(field, "recent_employer", "fill", value=standing.current_employer)
    if field.kind == "text" and standing.current_title and _RECENT_TITLE_RE.match(text):
        return Resolution(field, "recent_title", "fill", value=standing.current_title)
    if _OVER_18_RE.match(text):
        return _yes_no_stored(field, "over_18", str(answers.get("over_18") or ""))
    return None


# The pieces of a postal address that mean a lone "City" belongs to one.
_ADDRESS_COMPANIONS = frozenset({"street", "whole", "state", "zip"})


# --- Required checkbox groups ----------------------------------------------------------
#
# A box is ticked only when a value the student stored says exactly what the box says: their
# pronouns, or a stored Yes to relocating (_relocation_picks). No office, language or
# consent box is ever ticked: nothing the student stores names one.
def _checkbox_groups(fields: list[FieldSpec]) -> dict[tuple[str, str | int], list[int]]:
    """The positions of the checkboxes of `fields` by group: an Ashby box with a title
    (CHECKBOX_TITLE_SEP) joins the group of that title, and a run of adjacent boxes with
    none is one group."""
    groups: dict[tuple[str, str | int], list[int]] = {}
    run = 0
    in_run = False
    for index, f in enumerate(fields):
        if f.kind != "checkbox":
            in_run = False
            continue
        _, separator, title = f.label.partition(CHECKBOX_TITLE_SEP)
        if separator:
            groups.setdefault(("title", _plain(title)), []).append(index)
            in_run = False
            continue
        if not in_run:
            run += 1
        in_run = True
        groups.setdefault(("run", run), []).append(index)
    return groups


# A required location checkbox group: "Currently located in one of the listed cities on the
# job description", "Open to relocating to a city on the job description", "Only considering
# remote / won't consider relocation". With a stored Yes to relocating, the one box ticked is
# the relocation one. The group is told by its two signature options, whatever title or prefix
# the labels carry (a title the option already contains is not split off); a group without
# both, a relocation option that is negated, or two relocation options ticks nothing.
_RELOCATE_OPTION_RE = re.compile(
    r"\bopen\s+to\s+relocat\w+\s+to\s+(?:a|one\s+of\s+the|any)\s+(?:listed\s+)?"
    r"cit(?:y|ies)\s+(?:on|in|listed\s+(?:on|in))\s+the\s+(?:job\s+description|posting|listing)\b"
)
_LOCATED_LISTED_OPTION_RE = re.compile(
    r"\bcurrently\s+located\s+in\s+(?:one\s+of\s+)?(?:the\s+)?(?:listed\s+)?cit(?:y|ies)\b"
)


def _relocation_picks(fields: list[FieldSpec], answers: dict[str, str]) -> frozenset[int]:
    """The position of the one "open to relocating to a city on the job description" box of
    each required location group that also holds a "currently located in a listed city" box;
    none unless the stored willing_to_relocate is Yes."""
    if str(answers.get("willing_to_relocate") or "").strip().casefold() != "yes":
        return frozenset()
    picks: set[int] = set()
    for indexes in _checkbox_groups(fields).values():
        if len(indexes) < 2:
            continue
        texts = {
            i: _plain(fields[i].label.replace(CHECKBOX_TITLE_SEP, " ")) for i in indexes
        }
        wanted = [
            i
            for i, t in texts.items()
            if _RELOCATE_OPTION_RE.search(t)
            and not re.search(r"\bnot\s+open\b|\bnot\s+willing\b", t)
        ]
        located = [i for i, t in texts.items() if _LOCATED_LISTED_OPTION_RE.search(t)]
        if len(wanted) == 1 and located and fields[wanted[0]].required:
            picks.add(wanted[0])
    return frozenset(picks)


def resolve(
    fields: list[FieldSpec],
    answers: dict[str, str],
    resume_path: str | None,
    key_overrides: dict[str, str] | None = None,
    company: str | None = None,
    *,
    autoapply: bool = False,
    check_single_boxes: bool = False,
) -> list[Resolution]:
    """Decide what to do with each field, given the stored answer map.

    `key_overrides` maps a field's fingerprint (jobhunt.apply_assist.mapper)
    to a semantic key named by the LLM mapper for a field classify() missed.
    It only ever fills in for classify()'s None — a classify() hit is never
    second-guessed — and only when that None means the label named nothing:
    a label that matches some key pattern and was refused (a conflict, wording
    that points the other way) keeps its refusal, and the override is dropped.
    An override is also held to the same label shape classify() is
    (keys.allowed_keys_for): a key the shape rules out is dropped. A yes/no key
    (keys.YES_NO_KEYS) is always dropped, because only classify() settles which
    way such a question points, and so is a key decided from the posting
    (keys.POSTING_DERIVED_KEYS). In each case the field is asked about instead.
    `company` is the company the posting is for; classify() uses it to name a
    how-heard question that spells the company out (keys.classify).
    `autoapply` is True only for the unattended lane (jobhunt.autoapply). It adds
    the two things that lane may do and the assist lane may not: answer a
    required demographic question with its decline option (skipping an optional
    one), and emit the action "check" (value None) for a box a stored value names
    (pronouns, a Yes to relocating). With the default False every demographic
    question and every checkbox is asked about. No lane ticks a consent.
    A key the posting decides (keys.POSTING_DERIVED_KEYS) is read from `answers`
    like any other, so the caller merges posting_answers.posting_answers into it.
    `check_single_boxes` ([autoapply] check_single_boxes, default off; unattended lane only)
    also ticks the one box of a required checkbox group that says a stored answer
    (_single_box_picks). Pure: no DB, no network."""
    # Which pieces of a postal address the form asks for. A lone "City" is the
    # city of that address when a street, state or zip box sits beside it, and
    # a location question otherwise.
    address_pieces = frozenset(
        piece
        for f in fields
        if f.kind not in _UNSUPPORTED_KINDS and (piece := address_piece(f)) is not None
    )
    relocation_picks = _relocation_picks(fields, answers) if autoapply else frozenset()
    education = education_date_fields(fields) if autoapply else {}
    resolutions: list[Resolution] = []
    for index, f in enumerate(fields):
        resolutions.append(
            _resolve_one(
                f,
                answers,
                resume_path,
                key_overrides,
                company,
                autoapply=autoapply,
                address_pieces=address_pieces,
                relocate_pick=index in relocation_picks,
                education=education.get(index),
            )
        )
    single_picks: dict[int, Resolution] = {}
    if autoapply and check_single_boxes:
        single_picks = _single_box_picks(
            fields, resolutions, relocation_picks, answers, resume_path, company
        )
        for index, pick in single_picks.items():
            resolutions[index] = pick
    if autoapply:
        # Lever and Ashby put `required` on every box of a multi-select,
        # so once one box of a group is ticked (the relocation pick) its
        # other boxes would still resolve to "ask" and submit._digest_blockers would block
        # the form on each. Their required flag is cleared and they are skipped instead; the
        # live-page gate (submit.py group_checked) still checks that the group has a box ticked.
        picked = relocation_picks | frozenset(single_picks)
        for indexes in _checkbox_groups(fields).values():
            if not picked.intersection(indexes):
                continue
            for i in indexes:
                if i not in picked and resolutions[i].action == "ask":
                    resolutions[i] = Resolution(
                        dataclasses.replace(fields[i], required=False),
                        None,
                        "skip",
                        reason="left unticked: another box of this required group is ticked",
                    )
    return resolutions


# A group whose question or options touch any of these is the student's to answer by hand:
# a consent, certification, terms or policy box, a demographic question, a clearance, a
# fellowship or event list, a language list, an accommodation request, a signature.
_SINGLE_BOX_EXCLUDED_RE = re.compile(
    r"\b(?:consent\w*|agree\w*|acknowledg\w*|certif\w*|attest\w*|terms|conditions|privacy"
    r"|polic(?:y|ies)|i\s+understand|i\s+declare|signature|sign\s+below|authoriz\w*\s+(?:us|the\s+company)"
    r"|gender|sex|race|racial|ethnic\w*|hispanic|latin[oax]|veteran|military|disabilit\w*|pronouns?"
    r"|lgbt\w*|sexual|orientation|transgender|clearance|fellowships?|language|languages|fluen\w*"
    r"|accommodations?|sms|text\s+messag\w*)\b"
)
# Keys a group may be answered from: the stored yes/no answers (never the military one) and
# how-heard. A stored custom or per-job answer is accepted by its key prefix instead.
_SINGLE_BOX_KEYS = (YES_NO_KEYS - {"military_service"}) | {"how_heard"}


def _single_box_picks(
    fields: list[FieldSpec],
    resolutions: list[Resolution],
    relocation_picks: frozenset[int],
    answers: dict[str, str],
    resume_path: str | None,
    company: str | None,
) -> dict[int, Resolution]:
    """[autoapply] check_single_boxes: the one box to tick in each required checkbox group
    that is effectively single-choice for a question this tool already answers.

    The group is asked as the radio it is (its question as the label, its boxes as the
    options) and must resolve to a fill that equals the label of exactly ONE box. Only a
    Yes/No pair, a how-heard list, or a stored custom or per-job answer qualify, and only a
    group of two or more boxes with a title, a required box and no box already settled. Any
    box or question that names a consent, certification, demographic, clearance, fellowship
    or language, or whose answer provenance does not stand behind, ticks nothing."""
    from jobhunt.apply_assist import provenance  # provenance imports this module

    picks: dict[int, Resolution] = {}
    for kind_title, indexes in _checkbox_groups(fields).items():
        if kind_title[0] != "title" or len(indexes) < 2:
            continue
        if relocation_picks.intersection(indexes):
            continue
        if any(resolutions[i].action != "ask" for i in indexes):
            continue
        if not any(fields[i].required for i in indexes):
            continue
        owns = [fields[i].label.partition(CHECKBOX_TITLE_SEP)[0].strip() for i in indexes]
        title = fields[indexes[0]].label.partition(CHECKBOX_TITLE_SEP)[2].strip()
        if not title or not all(owns):
            continue
        if any(_SINGLE_BOX_EXCLUDED_RE.search(_plain(t)) for t in (title, *owns)):
            continue
        if len({_plain(o) for o in owns}) != len(owns):
            continue
        yes_no = sorted(_plain(o) for o in owns) == ["no", "yes"]
        group = FieldSpec(
            selector=fields[indexes[0]].selector,
            kind="radio",
            label=title,
            name=fields[indexes[0]].name,
            required=True,
            options=owns,
        )
        res = _resolve_one(group, answers, resume_path, None, company, autoapply=True)
        key = res.semantic_key or ""
        value = str(res.value or "").strip()
        if res.action != "fill" or res.draft or not key or not value:
            continue
        if key == "how_heard":
            stored = str(answers.get("how_heard") or "")
            if not (names_company_site(value, company) or _plain(value) == _plain(stored)):
                continue
        elif custom_questions.is_custom(key) or key.startswith(custom_questions.JOB_PREFIX):
            pass  # a stored answer to this very question: the one box that equals it
        elif key not in _SINGLE_BOX_KEYS or not yes_no:
            continue
        hits = [i for i, o in zip(indexes, owns) if _plain(o) == _plain(value)]
        if len(hits) != 1:
            continue
        if provenance.source_of(res, answers, resume_path) not in provenance.ALLOWED_SOURCES:
            continue
        picks[hits[0]] = Resolution(
            fields[hits[0]],
            key,
            "check",
            value=value,
            reason="your stored answer for this question",
            option_rule=res.option_rule,
            option_args=list(res.option_args),
        )
    return picks


def _resolve_one(
    field: FieldSpec,
    answers: dict[str, str],
    resume_path: str | None,
    key_overrides: dict[str, str] | None = None,
    company: str | None = None,
    *,
    autoapply: bool = False,
    address_pieces: frozenset[str] = frozenset(),
    relocate_pick: bool = False,
    education: tuple[str, str | None] | None = None,
) -> Resolution:
    if field.kind in _UNSUPPORTED_KINDS:
        return Resolution(field, None, "skip", reason="unsupported field kind")

    classified = classify(field, company)
    key = classified
    # classify() leaves "City" with the location keys: on its own it is a place
    # question. Beside a street, state or zip box it is the city of an address.
    if (
        key in (None, "location")
        and address_pieces & _ADDRESS_COMPANIONS
        and address_piece(field) in ("city", "bare_city")
    ):
        key = "address_city"
    overridden = False
    if key is None and key_overrides:
        key = key_overrides.get(fingerprint(field))
        overridden = key is not None

    # Sensitive/checkbox/file/cover_letter guards run AFTER the override is
    # applied, so a mapper override can never route around them — the
    # mapper only names a field, resolve() still decides what happens to it.
    if key in SENSITIVE_KEYS:
        # A required pronouns question classify() named is answered from the standing
        # pronouns; a mapper's pick never is.
        if autoapply and not overridden and key == "pronouns" and field.required:
            resolution = _pronouns_answer(field)
            if resolution is not None:
                return resolution
        # The unattended lane declines a demographic question for the candidate (see
        # above), but only one classify() named: a mapper's pick never does.
        if (
            autoapply
            and not overridden
            and key in _DEMOGRAPHIC_KEYS
            and field.kind != "checkbox"
        ):
            # The student's own stored choice first, when the form names exactly one option
            # for it; otherwise the decline the lane always gave.
            return self_id.answer(field, key, answers) or _decline_demographic(field, key)
        return Resolution(field, key, "ask", reason="sensitive — answer by hand")

    if field.kind == "checkbox":
        # The relocation box of a required location group (_relocation_picks, which needs a
        # stored Yes); classify() may name it willing_to_relocate, which is the same fact.
        # Every other box, consents and certifications included, is the student's to tick.
        if autoapply and relocate_pick and classified in (None, "willing_to_relocate"):
            return Resolution(
                field,
                "willing_to_relocate",
                "check",
                reason="your stored answer: willing to relocate",
            )
        return Resolution(field, key, "ask", reason="checkbox — never auto-checked")

    # The unattended lane sends a stored answer only for a question a whole-question rule
    # recognizes as asking about the applicant (whole_question.py). A keyword hit, or a
    # key the mapper picked for a label no rule recognizes, is left for the student; the
    # press-Send lane, where a person reads the page first, keeps the keyword answer.
    if autoapply and key is not None:
        if overridden:
            return Resolution(field, None, "ask", reason="unrecognized field")
        places = " ".join(answers.get(k, "") for k in ("work_location", "desired_location"))
        if not is_whole_question(field, key, company, places):
            return Resolution(
                field, key, "ask", reason="held back: not a question this tool recognizes as yours"
            )

    # What limits classify() limits the mapper too. The mapper only sees
    # fields classify() left unnamed, and a field is often unnamed precisely
    # because classify() refused it: its label is a question the stored answers
    # cannot answer (an essay prompt, a yes/no about something else), or it
    # matches two keys at once, or its wording points the other way ("Can you
    # work in the US without sponsorship?"). An LLM that picks a key for one of
    # those gets it filled with a stored answer to a different question. So an
    # override is accepted only when the label matches no key pattern at all
    # (classify() found nothing, it did not refuse), and then only for a key
    # the label shape allows.
    #
    # A yes/no key (work authorization, sponsorship, relocation) is never taken
    # from the mapper, whatever the shape allows. Only classify() settles which
    # way such a question points (keys._settle_polarity), and a pick skips that
    # step. "Do you have a valid visa?" classifies as None, yet its shape
    # allows every yes/no key: a work_authorization pick would type "Yes" for
    # someone who needs no visa. So that question goes to the user. A key the
    # posting decides (a work location, whether they have been here before) is
    # never taken from the mapper either: it names what the posting says, and
    # whether the question asks for it is classify()'s call alone.
    #
    # Every refusal is answered as a plain miss, with the key dropped, so a
    # textarea stays eligible for answer tailoring (fill.py gates that on this
    # exact reason).
    if overridden:
        allowed = allowed_keys_for(field)
        if (
            key in YES_NO_KEYS
            or key == "citizenship"
            or key in POSTING_DERIVED_KEYS
            or label_matches_any_key(field)
            or (allowed is not None and key not in allowed)
        ):
            return Resolution(field, None, "ask", reason="unrecognized field")

    if key in ("first_name", "last_name", "full_name", "preferred_name") and (
        _SIGNATURE_LABEL_RE.search(_plain(field.label))
    ):
        return Resolution(field, key, "ask", reason="a signature — sign it yourself")

    if key == "resume" and field.kind == "file":
        if resume_path:
            return Resolution(field, key, "upload", value=resume_path)
        return Resolution(field, key, "ask", reason="no resume path")

    if key == "cover_letter" and field.kind == "file":
        return Resolution(
            field, key, "ask", reason="cover letter file — attach by hand"
        )

    if key is None:
        if autoapply and not overridden:
            resolution = _job_answer(field, answers)
            if resolution is None:
                resolution = citizenship.answer(field, answers)
            if resolution is None:
                resolution = _autoapply_question(field, answers)
            if resolution is None:
                resolution = _factual_question(field, answers, company, education)
            if resolution is None:
                resolution = _custom_answer(field, answers)
            if resolution is not None:
                return resolution
        return Resolution(field, key, "ask", reason="unrecognized field")

    # Only a file input can take a resume or cover letter. Reaching here, the
    # field is not one (the file branches above returned), so the key names a
    # text box that merely mentions a resume; nothing stored belongs in it.
    if key in ("resume", "cover_letter"):
        return Resolution(
            field, key, "ask", reason=f"{key} on a non-file field — answer by hand"
        )

    # Unattended, an optional salary question is left blank: nothing says what
    # the candidate asks for, and a required one is answered from the posting (see
    # _salary_answer). The assist path keeps its old behavior: the stored answer.
    if autoapply and key in ("salary_expectation", "bonus_expectation") and not field.required:
        return Resolution(
            field, key, "skip", reason="optional salary question — left blank"
        )

    # A textarea is a free-text answer box, never a short stored value like a
    # name or a city. A key was named for it (by a label that mentions one),
    # but the box is asking for prose. A textarea with NO key keeps the plain
    # "unrecognized field" reason above, which is what lets fill.py hand it to
    # the answer tailor. The exceptions are the boxes that only LOOK like prose:
    # see _short_answer_textarea.
    if field.kind == "textarea" and not _short_answer_textarea(
        field, key, autoapply=autoapply
    ):
        return Resolution(
            field, key, "ask", reason="long-answer field — answer by hand"
        )

    # The candidate's own words (spec, "standing answers"): yes at any number of office days,
    # two years of experience, none since graduation. Unattended, they stand in for a
    # stored answer that is missing; a stored one still wins.
    if (
        autoapply
        and key in _autoapply_rule_answers()
        and not str(answers.get(key) or "").strip()
    ):
        answers = {**answers, key: _autoapply_rule_answers()[key]}

    # "Have you applied to <company> before?" (classify names it prior_relationship): when
    # posting_answers left it out (the company is on their resume or they have applied there),
    # the specific facts it keeps answer it (_prior_answer): Yes only for a submitted
    # application or a job on the resume.
    if (
        autoapply
        and key == "prior_relationship"
        and not str(answers.get(key) or "").strip()
    ):
        prior = _prior_answer(_clean_text(f"{field.label} {field.placeholder}"), answers)
        if prior is not None:
            answers = {**answers, key: prior}

    # "From where do you intend to work?" typed as city and state, with no city from the
    # posting: their own working-location text (standing working_location).
    if (
        autoapply
        and key == "work_location"
        and _standing().working_location
        and field.kind == "text"
        and not str(answers.get(key) or "").strip()
        and _WORKING_LOCATION_RE.search(_clean_text(f"{field.label} {field.placeholder}"))
    ):
        answers = {**answers, key: _standing().working_location}

    # "When can you start?" typed as a date, with no start date stored: their earliest start
    # (standing earliest_start), as the key-less "When could you begin?" already gets. A
    # bare "Start date" box (a job's or a school's dates) is not this: _START_TEXT_RE only
    # matches a question about when they could begin.
    if (
        autoapply
        and key == "start_date"
        and _standing().earliest_start
        and field.kind == "text"
        and not str(answers.get(key) or "").strip()
        and _START_TEXT_RE.search(_clean_text(f"{field.label} {field.placeholder}"))
    ):
        answers = {**answers, key: _standing().earliest_start_text}

    # "Preferred Internship/Co-Op Start Date" on a menu of dated terms ("Monday, May 10,
    # 2027- July 30, 2027"): the earliest term starting on or after their earliest start
    # (and ending by their latest end, when one is set). No earliest start: asked.
    if (
        autoapply
        and key == "start_date"
        and _standing().earliest_start
        and field.kind in ("select", "radio", "text")
        and _INTERNSHIP_START_RE.search(_clean_text(f"{field.label} {field.placeholder}"))
    ):
        standing = _standing()
        latest = standing.latest_end.isoformat() if standing.latest_end else ""
        # A react-select scans as text: a plain box still gets the stored start date, else
        # the standing one; an open menu is read with the rule (fill.py).
        typed = str(answers.get(key) or "").strip() or standing.earliest_start_text
        return _picked(
            field,
            key,
            typed,
            "internship_start",
            [standing.earliest_start.isoformat(), latest],
        )

    # The type of sponsorship is N/A when the stored sponsorship is No (they need none).
    # Derived here, not a standing answer in _autoapply_rule_answers(): any other stored
    # sponsorship (Yes, missing, empty) leaves the follow-up asked, and a stored type
    # still wins.
    if (
        autoapply
        and key == "sponsorship_type"
        and not str(answers.get(key) or "").strip()
        and str(answers.get("sponsorship") or "").strip().casefold() == "no"
    ):
        answers = {**answers, key: _SPONSORSHIP_TYPE_NA}

    # No GPA is stored on its own: the unattended lane reads it off the stored degree
    # line ("... GPA 3.17"), only where a form asks for one.
    if autoapply and key == "gpa" and not str(answers.get(key) or "").strip():
        derived = _gpa_from_degree(str(answers.get("degree") or ""))
        if derived is not None:
            return _derived_gpa_answer(field, key, derived, answers)

    if autoapply and key == "salary_expectation":
        resolution = _salary_confirm_answer(field, key)
        if resolution is not None:
            return resolution
    if autoapply and key in ("salary_expectation", "bonus_expectation"):
        resolution = _standing_pay_answer(field, key)
        if resolution is not None:
            return resolution
    if (
        autoapply
        and key == "field_of_study"
        and not str(answers.get(key) or "").strip()
    ):
        return _derived_field_of_study(field, key, answers)

    if autoapply and key == "how_heard":
        resolution = _how_heard_other_answer(field, key, answers, company)
        if resolution is not None:
            return resolution

    answer = _SPECIAL_ANSWERS.get(key)
    if answer is not None:
        resolution = answer(field, key, answers, company, address_pieces)
        if resolution is not None:
            return resolution

    stored = _stored_answer(key, answers)
    if stored is None:
        return Resolution(field, key, "ask", reason=f"no stored answer for '{key}'")
    return _ordinary_answer(field, key, stored, answers)


_BARE_LINKEDIN_RE = re.compile(
    r"^(?:your\s+|please\s+(?:enter|provide)\s+your\s+)?linkedin"
    r"(?:\s+(?:profile|url|link|account|profile\s+(?:url|link)))?\s*[:.]?$"
)


def _short_answer_textarea(
    field: FieldSpec, key: str, *, autoapply: bool = False
) -> bool:
    """Whether a textarea that `key` was named for takes a short stored answer
    after all: a legal name (DRW makes "Legal First Name" a textarea) or a street
    address. A how-did-you-hear box stays a long answer in the assist lane; the
    unattended lane fills the stored answer (2026-10-24: it is their own
    answer, not a drafted one)."""
    if key in ("first_name", "last_name", "full_name"):
        return is_legal_name_label(field)
    if key == "how_heard":
        return autoapply
    # A required long-answer box labelled just "LinkedIn" (Reducto, 2026-10-27) wants the
    # profile URL: the unattended lane fills the stored one; the assist lane asks.
    if key == "linkedin":
        return autoapply and _BARE_LINKEDIN_RE.match(_clean_text(field.label)) is not None
    # "If so, please specify the type of sponsorship required." is a one-word N/A.
    return key in ("address_street", "sponsorship_type")


def _stored_answer(key: str, answers: dict[str, str]) -> str | None:
    """The stored answer for `key`, or None when there is none. The one fallback:
    a preferred name that was never stored is the first name."""
    if key == "preferred_name" and not str(answers.get(key) or "").strip():
        return answers.get("first_name")
    return answers.get(key)


def _option_words(text: str) -> str:
    """An option's words with a leading "Yes," / "Yes -" and the punctuation taken off."""
    words = re.sub(r"[^a-z0-9]+", " ", str(text).casefold()).split()
    if len(words) > 1 and words[0] == "yes":
        words = words[1:]
    return " ".join(words)


def _job_answer(field: FieldSpec, answers: dict[str, str]) -> Resolution | None:
    """The student's answer to this question for THIS posting (job_answers), when the lane laid
    one over `answers` for this posting_id and the label matches exactly. A short answer only."""
    pid = getattr(answers, "posting_id", None)
    if pid is None or field.kind not in ("text", "number", "select", "radio"):
        return None
    label = field.label or ""
    key = custom_questions.job_key(pid, label)
    stored = str(answers.get(key) or "").strip()
    if not stored or custom_questions.job_refusal(label):
        return None
    if field.kind in _CHOICE_KINDS:
        found = [o for o in field.options if o.strip().casefold() == stored.casefold()]
        if len(found) != 1 or custom_questions.is_consent_option(found[0]):
            return None
        return Resolution(field, key, "fill", value=found[0])
    return Resolution(field, key, "fill", value=stored)


def _custom_answer(field: FieldSpec, answers: dict[str, str]) -> Resolution | None:
    """The student's stored answer to a question the classifier names nothing for, found by
    the question's normalised label (questions.custom_key). Short answers only: a text box, or
    a list that has exactly one matching option. Never a textarea, a checkbox or a file."""
    if field.kind not in ("text", "email", "tel", "url", "number", "select", "radio"):
        return None
    key = custom_questions.stored_id(custom_questions.custom_key(field.label or ""), field.label or "")
    if not custom_questions.is_custom(key):
        return None
    stored = str(answers.get(key) or "").strip()
    if not stored:
        return None
    if custom_questions.refusal(key, field.label or ""):
        return None
    if custom_questions.is_posting_specific(field.label or ""):
        return None  # about this posting: an answer stored earlier never fills it
    if field.kind in _CHOICE_KINDS:
        # A list: the option that is the answer. A Yes also settles the one option that is
        # "Yes, <the same answer>" only when the words after it equal the stored value; never
        # a consent-shaped option ("Yes, I agree to ...").
        word = _option_words(stored)
        found = [o for o in field.options if o.strip().casefold() == stored.casefold()]
        if not found:
            found = [
                o for o in field.options
                if not custom_questions.is_consent_option(o) and _option_words(o) == word
            ]
        if len(found) != 1 or custom_questions.is_consent_option(found[0]):
            return None
        return Resolution(field, key, "fill", value=found[0])
    return Resolution(field, key, "fill", value=stored)


def _ordinary_answer(
    field: FieldSpec, key: str, stored: str, answers: dict[str, str]
) -> Resolution:
    """The way a stored answer goes into a field when nothing about the key asks
    for more: typed into a text box, or matched to one option of a list."""
    country = _residence_country(field, key, answers)

    if field.kind in _CHOICE_KINDS:
        matched_option = _match_option(stored, field.options, key)
        if matched_option is None and country is not None:
            matched_option = _country_option(stored, country, field.options)
        if matched_option is None:
            matched_option = _affirmative_statement_option(
                field.options, key, stored
            )
        if matched_option is None:
            return Resolution(field, key, "ask", reason=_NO_OPTION)
        return Resolution(field, key, "fill", value=matched_option)

    # A react-select is scanned as plain text, so its options are unknown here.
    # A stored Yes or No to a yes/no question goes in as the menu's one option that is
    # that word or opens with it (DV Trading: "Yes, I am authorized to work ...").
    word = stored.strip()
    if field.kind == "text" and key in YES_NO_KEYS and word.casefold() in ("yes", "no"):
        if key in _STATEMENT_WORDS and word.casefold() == "yes":
            # Lithic: "Yes - I am within a commutable distance" and "Yes - I am willing
            # to relocate" both open with Yes, so the plain word names two. The same
            # statement fallback a visible list gets picks the one that says relocate.
            return _picked(field, key, word, "yes_no_statement", [word, key])
        return _picked(field, key, word, "yes_no", [word])
    # fill.py tries the country only if the menu has no option for the city.
    fallback = country if field.kind == "text" else None
    return Resolution(field, key, "fill", value=stored, fallback_value=fallback)


# --- Stored answers that need more than a text match -------------------------------
#
# Each function below takes over one key's answer when the field has something the
# ordinary path (_ordinary_answer) cannot do with a stored string: a range list, a
# yes/no, a posting-derived number. It returns None to hand the field back to the
# ordinary path, so a field it has no rule for is answered exactly as before. A
# list the rule cannot settle (no option, or two) is always asked, never guessed.

_NUMBER = r"\$?\s*(\d[\d,]*(?:\.\d+)?)\s*(k\b)?"
_SEPARATOR = r"\s*(?:-|–|—|to)\s*"
_BETWEEN_RE = re.compile(_NUMBER + _SEPARATOR + _NUMBER)
_LONE_NUMBER_RE = re.compile(_NUMBER)
_ABOVE_RE = re.compile(
    r"(?P<excl>more\s+than|over|above|greater\s+than|>)\s*" + _NUMBER
    + r"|(?P<incl>at\s+least|minimum(?:\s+of)?|>=)\s*" + _NUMBER
    + r"|" + _NUMBER + r"\s*(?:\+|plus\b|or\s+(?:more|above|higher|greater|over)\b"
    r"|and\s+(?:up|above|over|higher)\b)"
)  # fmt: skip
_BELOW_RE = re.compile(
    r"(?P<excl>less\s+than|under|below|fewer\s+than|<)\s*" + _NUMBER
    + r"|(?P<incl>up\s+to|at\s+most|maximum(?:\s+of)?|<=)\s*" + _NUMBER
    + r"|" + _NUMBER + r"\s*(?:or\s+(?:less|fewer|below|lower|under)\b"
    r"|and\s+(?:below|under|lower)\b)"
)  # fmt: skip


def _num(digits: str, thousands: str | None) -> float:
    value = float(digits.replace(",", ""))
    return value * 1000 if thousands else value


def _first_number(match: re.Match[str]) -> float:
    """The number a qualifier match (_ABOVE_RE, _BELOW_RE) found, whichever of
    its three alternatives matched."""
    found = _LONE_NUMBER_RE.search(match.group(0))
    return _num(*found.groups()) if found else 0.0


def _option_range(
    option: str,
) -> tuple[float | None, bool, float | None, bool] | None:
    """The numeric range an option stands for, as (low, low_inclusive, high,
    high_inclusive) with None for an open end, or None when the option is not a
    range ("Prefer not to say"). "3.0 - 3.29", "1-3 years", "5+ years", "Less
    than 1 year", "$100K - $120K", "Below 3.0", "3.5 and above", "2"."""
    text = " ".join(str(option or "").casefold().replace("’", "'").split())
    above = _ABOVE_RE.search(text)
    if above:
        return _first_number(above), above.group("excl") is None, None, False
    below = _BELOW_RE.search(text)
    if below:
        return None, False, _first_number(below), below.group("excl") is None
    between = _BETWEEN_RE.search(text)
    if between:
        low_d, low_k, high_d, high_k = between.groups()
        # "100-120k": the k is shared.
        low = _num(
            low_d, low_k or (high_k if float(low_d.replace(",", "")) < 1000 else None)
        )
        return low, True, _num(high_d, high_k), True
    lone = list(_LONE_NUMBER_RE.finditer(text))
    if len(lone) == 1:
        value = _num(*lone[0].groups())
        return value, True, value, True
    return None


def _in_range(
    value: float, bounds: tuple[float | None, bool, float | None, bool]
) -> bool:
    low, low_incl, high, high_incl = bounds
    if low is not None and (value < low or (value == low and not low_incl)):
        return False
    if high is not None and (value > high or (value == high and not high_incl)):
        return False
    return True


def _range_option(value: float, options: list[str]) -> str | None:
    """The one option whose numeric range holds `value`, or None when no option
    or two do (a range list that overlaps is not read: it is asked)."""
    hits = []
    for option in options:
        bounds = _option_range(option)
        if bounds is not None and _in_range(value, bounds):
            hits.append(option)
    return hits[0] if len(hits) == 1 else None


def _stored_number(stored: str) -> float | None:
    """The number a stored answer opens with: 3.17, "2 years" -> 2.0."""
    found = re.match(r"\s*\$?(\d[\d,]*(?:\.\d+)?)", stored or "")
    return float(found.group(1).replace(",", "")) if found else None


def _plain_number(value: float) -> str:
    return str(int(value)) if value == int(value) else str(value)


def _yes_no_option(options: list[str], answer: str) -> str | None:
    """The option that is `answer` ("Yes" or "No"): the same word, or an option
    opening with it ("Yes, I am", "No - I have not"). Never a substring ("know"
    holds "no"). None when there is not exactly one."""
    word = answer.strip().casefold()
    exact = [o for o in options if o.strip().casefold() == word]
    if len(exact) == 1:
        return exact[0]
    opening = [o for o in options if re.match(re.escape(word) + r"\b(?!')", _plain(o))]
    return opening[0] if len(opening) == 1 else None


# A relocation or office-attendance list whose options are statements, not Yes/No
# (Ashby, 2026-10-26: "I will relocate and am happy to work in office", "Willing to
# relocate to New York", "I am able to be in-person in San Francisco"). The candidate will
# relocate to be within an hour of any office, and on-site is Yes, so a stored Yes takes
# the one option that says so with no negation in it.
_STATEMENT_NEGATION_RE = re.compile(
    r"\b(?:not|no|never|unable|cannot|only)\b|n['\u2019]t\b"
)
_RELOCATE_WORD_RE = re.compile(r"\b(?:relocat\w*|move|moving)\b")
_ABLE_WORD_RE = re.compile(
    r"\b(?:able|willing|happy|will|comfortable|ok|okay|fine|excited)\b"
)
# An office-attendance option must also name the office and never be a remote one
# ("I am happy to work remotely" is not the on-site Yes).
_OFFICE_WORD_RE = re.compile(
    r"\b(?:offices?|on[\s-]*site|onsite|in[\s-]*person|in[\s-]*office)\b"
)
_REMOTE_WORD_RE = re.compile(r"\bremote(?:ly)?\b")
_STATEMENT_WORDS = {
    "willing_to_relocate": _RELOCATE_WORD_RE,
    "onsite_ok": _ABLE_WORD_RE,
}


def _affirmative_statement_option(
    options: list[str], key: str, answer: str
) -> str | None:
    """The one option of a list of statements that is the candidate's Yes: no negation and,
    for a relocation question, a word about relocating or moving, for an
    office-attendance question, a word of ability or willingness that also names the
    office or in-person and is not a remote option. None when the stored
    answer is not Yes, the key is any other, or there are not exactly one such option
    (none or two: the list is asked)."""
    if answer.strip().casefold() != "yes" or key not in _STATEMENT_WORDS:
        return None
    says_yes = [
        o
        for o in options
        if _STATEMENT_WORDS[key].search(_plain(o))
        and not _STATEMENT_NEGATION_RE.search(_plain(o))
        and (
            key != "onsite_ok"
            or (
                _OFFICE_WORD_RE.search(_plain(o))
                and not _REMOTE_WORD_RE.search(_plain(o))
            )
        )
    ]
    return says_yes[0] if len(says_yes) == 1 else None


def _fill_choice(field: FieldSpec, key: str, option: str | None) -> Resolution:
    if option is None:
        return Resolution(field, key, "ask", reason=_NO_OPTION)
    return Resolution(field, key, "fill", value=option)


def _is_choice(field: FieldSpec) -> bool:
    return field.kind in _CHOICE_KINDS


def _yes_no_answer(field, key, answers, company, address_pieces) -> Resolution | None:
    """A stored Yes or No (military service, defense work, office days, whether
    they have been here before, whether they were referred). A list takes the Yes or No
    option, strictly; anything else stored is the ordinary path's."""
    stored = (answers.get(key) or "").strip()
    if stored.casefold() not in ("yes", "no") or not _is_choice(field):
        return None
    option = _yes_no_option(field.options, stored)
    if option is None:
        option = _affirmative_statement_option(field.options, key, stored)
    return _fill_choice(field, key, option)


def _count_answer(field, key, answers, company, address_pieces) -> Resolution | None:
    """Years of experience, or of full-time work since graduation (stored "2
    years", "0 years"). "N or more years?" is a yes/no: Yes when the stored years
    reach N. A list of ranges takes the range holding the number; a number box
    or a text box takes the bare number."""
    years = _stored_number(str(answers.get(key) or ""))
    if years is None:
        return None
    at_least = years_at_least(field)
    if at_least is not None:
        answer = "Yes" if years >= at_least else "No"
        if _is_choice(field):
            return _fill_choice(field, key, _yes_no_option(field.options, answer))
        return Resolution(field, key, "fill", value=answer)
    if _is_choice(field):
        option = _range_option(years, field.options)
        # No range holds the number: the list is asked, not read by substring.
        return _fill_choice(field, key, option)
    return Resolution(field, key, "fill", value=_plain_number(years))


_DEGREE_GPA_RE = re.compile(r"\bGPA\s*:?\s*([0-4]\.\d{1,2})\b", re.IGNORECASE)


def _gpa_from_degree(degree: str) -> str | None:
    """The GPA a stored degree line states ("B.S. ... GPA 3.17"), or None."""
    found = _DEGREE_GPA_RE.search(degree)
    return found.group(1) if found else None


# A GPA label the degree line's GPA does not answer: another school level, a different
# scale, a weighted or major-only figure, a percent.
_GPA_OTHER_RE = re.compile(
    r"\bhigh\s*school\b|\bsecondary\b|\bgrad(?:uate)?\b|\bmba\b|\bmaster'?s?\b"
    r"|\bphd\b|\bdoctora\w*\b|\bmajor\b|\bweighted\b|\bscale\b|\bout\s+of\b"
    r"|\bpercent\w*|%"
)
_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")
# Labels that rule the derived degree GPA out even on a 4.0 menu (scale words are fine).
_GPA_OTHER_NOT_SCALE_RE = re.compile(
    r"\bhigh\s*school\b|\bsecondary\b|\bmajor\b|\bweighted\b|\bpercent\w*|%"
)
# The most a 4.0-scale option list can hold (a 4.3 scale is the highest in use).
_GPA_SCALE_MAX = 4.3


def _derived_gpa_answer(field, key, derived: str, answers=None) -> Resolution:
    """The GPA read off the stored degree line, for the form's GPA question. Only a
    label that asks for the degree's own cumulative GPA takes it: a school level, a
    scale, a weighted or percent figure, or any number but 4.0 in the label is asked.
    A list is read by its range buckets alone, and only when every number in it fits
    a 4.0 scale; a list no bucket settles is asked."""
    label = " ".join(field.label.casefold().replace("\u2019", "'").split())
    if _is_choice(field):
        resolution = _gpa_level_answer(field, key, answers or {})
        if resolution is not None:
            return resolution
        if not _GPA_OTHER_NOT_SCALE_RE.search(label):
            floor = _gpa_floor_option(derived, field.options)
            if floor is not None:
                return Resolution(field, key, "fill", value=floor)
    numbers = [float(n) for n in _NUMBER_RE.findall(label)]
    if _GPA_OTHER_RE.search(label) or any(n != 4.0 for n in numbers):
        return Resolution(
            field, key, "ask", reason="GPA question is not the degree's cumulative GPA"
        )
    if not _is_choice(field):
        return Resolution(field, key, "fill", value=derived)
    in_options = [float(n) for o in field.options for n in _NUMBER_RE.findall(o)]
    if not in_options or max(in_options) > _GPA_SCALE_MAX:
        return Resolution(field, key, "ask", reason=_NO_OPTION)
    return _fill_choice(field, key, _range_option(float(derived), field.options))


def _gpa_answer(field, key, answers, company, address_pieces) -> Resolution | None:
    """A text box gets the stored GPA; a list of ranges gets the range holding it
    ("3.0 - 3.29" for 3.17)."""
    gpa = _stored_number(str(answers.get(key) or ""))
    if gpa is not None and field.kind == "text":
        # A react-select reads as a text box: a graduate-level GPA is "Not Applicable",
        # and a 4.0-scale menu is floored (fill.py applies the rule to the open menu); a
        # plain box still gets the stored number.
        resolution = _gpa_level_answer(field, key, answers)
        if resolution is not None:
            return resolution
        stored = _stored_answer(key, answers)
        if stored is None:
            return None
        plain = _ordinary_answer(field, key, stored, answers)
        if plain.action != "fill":
            return None
        return dataclasses.replace(plain, option_rule="gpa_floor", option_args=[str(gpa)])
    if gpa is None or not _is_choice(field):
        return None
    resolution = _gpa_level_answer(field, key, answers)
    if resolution is not None:
        return resolution
    option = _range_option(gpa, field.options)
    if option is None:
        # "3.8 out of 4.0" style menus: the highest option NOT above the true GPA.
        option = _gpa_floor_option(str(gpa), field.options)
    return Resolution(field, key, "fill", value=option) if option else None


def _gpa_level_answer(field, key, answers) -> Resolution | None:
    """A GPA question for a master's or doctorate: "Not Applicable" when setup says the
    degree in progress is a bachelor's and the menu has that option, else asked. None for
    any other label (an undergraduate or plain GPA is the caller's)."""
    label = _plain(f"{field.label} {field.placeholder}")
    if _GRAD_LEVEL_RE.search(label) and not _UNDERGRAD_LEVEL_RE.search(label):
        return _level_not_applicable(field, key, answers)
    return None


_BUSINESS_AND_MANAGEMENT_RE = re.compile(
    r"^business(?:\s+administration)?(?:\s+and\s+management)?$"
    r"|^business\s+and\s+administration$|^business\s+management$"
)


def _field_of_study_answer(
    field, key, answers, company, address_pieces
) -> Resolution | None:
    """A list takes, in order: the stored field exactly; for a business degree,
    the one option that is business and/or management ("Business & Management",
    "Business Administration and Management"). Several candidates are asked."""
    stored = str(answers.get(key) or "").strip()
    if not stored or not _is_choice(field):
        return None

    def norm(text: str) -> str:
        return " ".join(
            _plain(text).replace("&", " and ").replace("/", " and ").split()
        )

    wanted = norm(stored)
    exact = [o for o in field.options if norm(o) == wanted]
    if len(exact) == 1:
        return Resolution(field, key, "fill", value=exact[0])
    if "business" not in wanted.split():
        return None
    named = [o for o in field.options if _BUSINESS_AND_MANAGEMENT_RE.match(norm(o))]
    if len(named) == 1:
        return Resolution(field, key, "fill", value=named[0])
    if named:
        return Resolution(field, key, "ask", reason=_NO_OPTION)
    return None


_DEGREE_PREFIX_RE = re.compile(
    r"^\s*(?:b\.?[sa]\.?|bba|bachelor(?:['\u2019]s)?(?:\s+of\s+(?:science|arts))?)"
    r"\s*(?:in\s+)?",
    re.IGNORECASE,
)
_DEGREE_TAIL_RE = re.compile(r"\s+[\u2014\u2013]\s+")


def _major_parts(degree: str) -> list[str]:
    """The majors of a stored degree line, in order: "B.S. Business Administration,
    Finance \u2014 Example University, Dec 2026" -> ["Business Administration", "Finance"].
    Empty when the line does not open with a bachelor's degree."""
    if not _BACHELOR_RE.match(_plain(degree)):
        return []
    major = _DEGREE_TAIL_RE.split(degree, maxsplit=1)[0]
    major = _DEGREE_PREFIX_RE.sub("", major, count=1)
    return [part.strip() for part in major.split(",") if part.strip()]


def _derived_field_of_study(field, key, answers) -> Resolution:
    """The unattended lane's discipline when none is stored: the first major of the
    stored degree that equals exactly one option. A form with none of them is asked."""
    parts = _major_parts(str(answers.get("degree") or ""))
    if not parts:
        return Resolution(field, key, "ask", reason=f"no stored answer for '{key}'")
    if _is_choice(field):
        # A business degree takes the list's business/management option
        # ("Business & Management"), the way a stored field does.
        resolution = _field_of_study_answer(
            field, key, {**answers, key: parts[0]}, None, None
        )
        if resolution is not None and resolution.action == "fill":
            return resolution
    return _picked(field, key, parts[0], "first_unique_equal", parts)


_DOLLARS_RE = re.compile(r"\$\s*(\d[\d,]*(?:\.\d+)?)\s*(k\b)?", re.IGNORECASE)
_CONFIRM_RE = re.compile(
    r"\b(?:confirm\w*|align\w*|agree\w*|comfortable|acceptable|consistent\s+with"
    r"|within\s+(?:your\s+)?(?:expectations?|range))\b"
)


# A sentence about the role's own pay, a bare figure ("80k", "90000-110000") or a question
# whether the student accepts the company's pay: never answered with the stored expectation.
_PAY_STATEMENT_RE = re.compile(
    r"(?:our|the pay|the salary|this role|compensation for this)\b"
)
_PAY_FIGURE_RE = re.compile(r"\d\s*k\b|\d\s*(?:-|\u2013|\u2014|to)\s*\$?\d")
_PAY_ACCEPT_RE = re.compile(
    r"\b(?:ok|okay|comfortable|fine|acceptable)\s+with\s+(?:this|that|it)\b"
    r"|\bis\s+(?:this|that|it)\s+(?:ok|okay|acceptable|fine)\b"
    r"|\b(?:will|does|would)\s+(?:this|that|it)\s+work\b"
)


def _salary_confirm_answer(field, key) -> Resolution | None:
    """A question that states the role's pay and asks whether they accept it ("... the
    salary for this role is $97,000. Please confirm that this aligns with your desired
    salary") is theirs: a stored expectation is not an agreement to a figure. None when
    the label is no such question."""
    text = f"{field.label} {field.placeholder}"
    low = " ".join(text.casefold().split())
    # A $ figure in the label is the company's, unless it is only an example of the format.
    example = re.search(r"\be\.?g\.?\b|for example|such as|\bex:", low)
    states_pay = bool(_PAY_STATEMENT_RE.match(low)) or (
        bool(_DOLLARS_RE.search(text)) and not example
    )
    figure = bool(_DOLLARS_RE.search(text) or _PAY_FIGURE_RE.search(low))
    asks_ok = bool(_PAY_ACCEPT_RE.search(low))
    if not (states_pay or asks_ok or (figure and _CONFIRM_RE.search(low))):
        return None
    return Resolution(field, key, "ask", reason="agreeing to the posted pay — answer by hand")


# A stored degree opening with an abbreviation or the word: "B.S. Business Administration,
# Finance — Example University, Dec 2026", "Bachelor of Science in Finance", "BA".
_BACHELOR_RE = re.compile(r"^(?:b\.?[sa]\.?|bba|bachelor(?:'?s)?)(?=[\s.,'(]|$)")

# A question about a COMPLETED degree ("highest level of education completed", "Have you
# earned a bachelor's?"). While the stored graduation date is ahead, "Bachelor's" would claim
# more than is true; only an option that says in progress / expected answers it.
_COMPLETED_DEGREE_RE = re.compile(
    r"\b(?:complet\w*|obtain\w*|earn\w*|confer\w*|graduat\w*|award\w*)\b"
    r"|\bhighest\s+(?:level\s+of\s+)?(?:degree|education|educational)\b"
)
_IN_PROGRESS_OPTION_RE = re.compile(
    r"\bin[\s-]+progress\b|\bpursuing\b|\bcurrently\s+(?:enrolled|pursuing|attending)\b"
    r"|\benrolled\b|\bexpected\b|\bexpecting\b|\banticipated\b|\bcurrent\s+student\b"
)


# Rules whose answer is only ever an option of a menu: a box with no menu is not filled.
# (degree_bachelor and gpa_floor are not here: a plain Degree or GPA box is still typed.)
MENU_ONLY_RULES = frozenset(
    {
        "decline",
        "acknowledge",
        "grad_month_year",
        "not_applicable",
        "citizenship",
        "self_id",
    }
)


# --- Education and timing menus (2026-12-11) -------------------------------------------
#
# Menus spell the same fact many ways: "Bachelor's Degree", "Bachelors", "Bachelor of
# Science", "BS"; "05/2029" or "May 2029"; "3.8 out of 4.0". Each matcher below names the
# one option that is TRUE of the student, never one that claims more (a GPA is floored to
# the highest option not above it, a degree is the one the student is pursuing), and none
# when the menu offers no such option or two.

_NOT_APPLICABLE_RE = re.compile(r"not applicable|n/?a|none|no (?:such )?degree")


def _alnum(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", re.sub(r"[.']", "", _plain(text))).split())


_BACHELOR_SPELLINGS = {
    "science": ("bachelor of science", "bachelors of science", "bs", "bsc", "bs degree"),
    "arts": ("bachelor of arts", "bachelors of arts", "ba", "bachelor of art", "ba degree"),
}
_BACHELOR_GENERIC = (
    "bachelors degree",
    "bachelor degree",
    "bachelors",
    "bachelor",
)


def _bachelor_option(stored: str, options: list[str]) -> str | None:
    """The one option naming the stored bachelor's degree: the stored text itself, then
    its kind spelled out or abbreviated (a stored "B.S." takes "Bachelor of Science" or
    "BS", never "Bachelor of Arts"), then the generic "Bachelor's Degree" / "Bachelors",
    then the one option opening with "Bachelor". A tier that names two options picks
    nothing; a tier that names none passes to the next."""
    wanted = _alnum(stored)
    kind = (
        "science"
        if re.match(r"(?:bs|bsc|bachelors? of science)\b", wanted)
        else "arts"
        if re.match(r"(?:ba|bachelors? of arts?)\b", wanted)
        else None
    )
    tiers: list[tuple[str, ...]] = []
    if wanted:
        tiers.append((wanted,))
    if kind:
        tiers.append(_BACHELOR_SPELLINGS[kind])
    tiers.append(_BACHELOR_GENERIC)
    for tier in tiers:
        # Spellings of one fact ("Bachelor's Degree" and "Bachelors"), preferred in the
        # order listed; one spelling that two options share is ambiguous.
        for name in tier:
            hits = [o for o in options if _alnum(o) == name]
            if len(hits) == 1:
                return hits[0]
            if hits:
                return None
    opening = [o for o in options if re.match(r"bachelor(?:'?s)?\b", _plain(o))]
    return opening[0] if len(opening) == 1 else None


_MONTH_NUMBERS = {name[:3]: i + 1 for i, name in enumerate(
    ("january", "february", "march", "april", "may", "june", "july", "august",
     "september", "october", "november", "december")
)}  # fmt: skip


def _option_month_year(option: str) -> tuple[int, int] | None:
    """(year, month) of an option that is nothing but a month and a year: "05/2029",
    "5-2029", "2029-05", "May 2029", "May, 2029". A range or a season is None."""
    text = _plain(option).strip(" .")
    found = re.fullmatch(r"(\d{1,2})\s*[/.-]\s*(\d{4})", text)
    if found:
        month, year = int(found.group(1)), int(found.group(2))
    else:
        found = re.fullmatch(r"(\d{4})\s*[/.-]\s*(\d{1,2})", text)
        if found:
            year, month = int(found.group(1)), int(found.group(2))
        else:
            found = re.fullmatch(r"([a-z]{3,9})\.?,?\s+(\d{4})", text)
            if not found or found.group(1)[:3] not in _MONTH_NUMBERS:
                return None
            month, year = _MONTH_NUMBERS[found.group(1)[:3]], int(found.group(2))
    return (year, month) if 1 <= month <= 12 else None


def _month_year_option(year: int, month: int, options: list[str]) -> str | None:
    hits = [o for o in options if _option_month_year(o) == (year, month)]
    return hits[0] if len(hits) == 1 else None


_GPA_OPTION_RE = re.compile(
    r"(\d(?:\.\d{1,2})?)\s*(?:out\s+of|/)\s*(\d(?:\.\d+)?)"
)


def _gpa_floor_option(gpa: str, options: list[str]) -> str | None:
    """The highest option not above the true GPA ("3.7 out of 4.0" for 3.75), never a
    higher one. Only options that state a 4.0 scale count ("3.8 out of 4.0", "3.8/4.0");
    a bare number, a range, "Not Applicable" or another scale ("4.5 out of 5.0") is not a
    candidate."""
    try:
        true_gpa = float(gpa)
    except ValueError:
        return None
    parsed: list[tuple[float, str]] = []
    for option in options:
        found = _GPA_OPTION_RE.fullmatch(_plain(option).strip(" ."))
        if found is None:
            continue
        if float(found.group(2)) != 4.0:
            continue  # a 5.0-scale list beside the 4.0 one is not this answer's
        parsed.append((float(found.group(1)), option))
    below = [(value, option) for value, option in parsed if value <= true_gpa]
    if not below:
        return None
    best = max(value for value, _ in below)
    hits = [option for value, option in below if value == best]
    return hits[0] if len(hits) == 1 else None


_DATE_WORDS = (
    r"(?P<{p}m>[a-z]{{3,9}})\.?\s+(?P<{p}d>\d{{1,2}})(?:st|nd|rd|th)?,?\s+(?P<{p}y>\d{{4}})"
)
_DATE_RANGE_RE = re.compile(
    r"(?:[a-z]+day,?\s+)?" + _DATE_WORDS.format(p="s")
    + r"\s*(?:-|\u2013|\u2014|to|through)\s*(?:[a-z]+day,?\s+)?" + _DATE_WORDS.format(p="e")
)


def _spelled_date(match: re.Match, prefix: str) -> date | None:
    month = _MONTH_NUMBERS.get(match.group(prefix + "m")[:3])
    if month is None:
        return None
    try:
        return date(int(match.group(prefix + "y")), month, int(match.group(prefix + "d")))
    except ValueError:
        return None


def _internship_start_option(earliest: str, latest: str, options: list[str]) -> str | None:
    """Of options spelling a dated term ("Monday, May 10, 2027- July 30, 2027"), the one
    with the earliest start on or after the student's earliest start, and, when a latest
    end is known, an end on or before it. Options that are not a dated term are passed
    over; two options with that same start pick nothing."""
    try:
        first = date.fromisoformat(earliest)
        last = date.fromisoformat(latest) if latest else None
    except ValueError:
        return None
    fits: list[tuple[date, str]] = []
    for option in options:
        found = _DATE_RANGE_RE.search(_plain(option))
        if found is None:
            continue
        start, end = _spelled_date(found, "s"), _spelled_date(found, "e")
        if start is None or end is None or start < first or end < start:
            continue
        if last is not None and end > last:
            continue
        fits.append((start, option))
    if not fits:
        return None
    soonest = min(start for start, _ in fits)
    hits = [option for start, option in fits if start == soonest]
    return hits[0] if len(hits) == 1 else None


def pick_option(rule: str, args: list[str], options: list[str]) -> str | None:
    """The one option `rule` names in `options`, or None when it names none or two.
    "starts_with": the single option opening with args[0] as a word ("Bachelor" for
    "Bachelor's Degree", "Yes" for "Yes, I understand ..."). "first_unique_equal": the
    first of `args`, in order, that equals (case-insensitively) exactly one option.
    "yes_no" (args = [answer]): the one option that is the Yes or No or opens with it.
    "yes_no_statement" (args = [answer, key]): "yes_no", else the one affirmative
    statement option of a relocation or office-attendance list.
    "pronouns": the one option that is the standing pronouns ("He/Him/His", "he/him", "He").
    "school": the one option naming the standing school or one of its aliases.
    An unknown rule picks nothing. fill.py reads a react-select's menu with this."""
    if rule == "degree_bachelor":
        return _bachelor_option(args[0] if args else "", options)
    if rule == "grad_month_year" and len(args) >= 2:
        return _month_year_option(int(args[0]), int(args[1]), options)
    if rule == "not_applicable":
        hits = [o for o in options if _NOT_APPLICABLE_RE.fullmatch(_plain(o).strip(" .*"))]
        return hits[0] if len(hits) == 1 else None
    if rule == "gpa_floor" and args:
        return _gpa_floor_option(args[0], options)
    if rule == "internship_start" and args:
        return _internship_start_option(args[0], args[1] if len(args) > 1 else "", options)
    if rule == "citizenship" and len(args) == 3:
        return citizenship.pick(args[0], args[1], args[2], options)
    if rule == "self_id" and len(args) == 4:
        # A stored self-identification answer; a menu that names no single option for it
        # gets the decline option, as the unattended lane always answered these.
        return self_id.pick(args[0], args[1], args[2], args[3], options) or pick_option(
            "decline", [], options
        )
    if rule == "in_progress":
        # The one option that says the degree is under way or expected, never "some
        # college" or a finished degree.
        hits = [o for o in options if _IN_PROGRESS_OPTION_RE.search(_plain(o))]
        return hits[0] if len(hits) == 1 else None
    if rule == "decline":
        # The one option that declines to answer ("Decline To Self Identify", "I don't
        # wish to answer"); a substantive option is never one.
        hits = [o for o in options if _DECLINE_OPTION_RE.search(_plain(o))]
        return hits[0] if len(hits) == 1 else None
    if rule == "school":
        # The one option of a school list that names the standing school (or an alias);
        # never "Other (School Not Listed)": with none, or two, nothing is picked.
        matcher = _school_option_re()
        if matcher is None:
            return None
        hits = [o for o in options if matcher.search(_plain(o))]
        return hits[0] if len(hits) == 1 else None
    if rule == "pronouns":
        matcher = _pronouns_option_re(_standing().pronouns)
        if matcher is None:
            return None
        hits = [o for o in options if matcher.fullmatch(_plain(o))]
        return hits[0] if len(hits) == 1 else None
    if rule == "acknowledge":
        # The one option that assents ("Yes", "I acknowledge", "I agree"); never one
        # that withholds it.
        hits = [
            o
            for o in options
            if _ACK_OPTION_RE.match(_plain(o)) and not _WITHHELD_RE.search(_plain(o))
        ]
        return hits[0] if len(hits) == 1 else None
    if rule == "starts_with" and args:
        # "Bachelor" also opens "Bachelors" and "Bachelor's" (one optional ending).
        opening = re.compile(re.escape(_plain(args[0])) + r"(?:'?s)?\b")
        hits = [o for o in options if opening.match(_plain(o))]
        return hits[0] if len(hits) == 1 else None
    if rule == "first_unique_equal":
        for arg in args:
            hits = [o for o in options if _plain(o) == _plain(arg)]
            if len(hits) == 1:
                return hits[0]
    if rule == "yes_no" and args:
        # A stored Yes or No against a menu that spells it out ("Yes, I am authorized to
        # work ...", "No, I will not require sponsorship ..."): the option that is the
        # word or opens with it, never a substring ("Now" holds "no"), and only when
        # exactly one does, so a crowded menu or one holding only the other answer
        # picks nothing.
        return _yes_no_option(options, args[0])
    if rule == "yes_no_statement" and len(args) >= 2:
        # A relocation or office-attendance Yes against a menu that may spell it as
        # "Yes - I am willing to relocate" beside another "Yes - ...": the plain Yes/No
        # option when it names exactly one, else the one affirmative statement option
        # (_affirmative_statement_option). Two, or none, picks nothing.
        return _yes_no_option(options, args[0]) or _affirmative_statement_option(
            options, args[1], args[0]
        )
    if rule == "country" and args:
        # The one option that is the stored country, the same text or the same place
        # ("United States of America" for "United States"); equality only.
        hits = [
            o for o in options
            if _plain(o) == _plain(args[0]) or same_place(args[0], o)
        ]  # fmt: skip
        return hits[0] if len(hits) == 1 else None
    if rule == "affirm":
        # A commitment they make (in the office, relocating, travel): the Yes option, else
        # the one affirmative statement of an office-attendance or relocation list, else
        # the one assenting option ("I understand", "I acknowledge").
        return (
            _yes_no_option(options, "Yes")
            or _affirmative_statement_option(options, "onsite_ok", "Yes")
            or _affirmative_statement_option(options, "willing_to_relocate", "Yes")
            or pick_option("acknowledge", [], options)
        )
    if rule == "company_site_or_other":
        # args = [stored text, company]. The company-site option "company_site" names, else
        # the one "Other" option when no option names any site or the company (so "Other"
        # is true and no site option was passed over); with any such option, none.
        company_name = args[1] if len(args) > 1 and args[1] else None
        site = pick_option("company_site", args[:1], options)
        if site is not None:
            return site
        synonym = _how_heard_synonym_option(options, company_name)
        if synonym is not None:
            return synonym
        if any(names_company_site(o, company_name) or _names_any_site(o, company_name) for o in options):
            return None
        others = [o for o in options if _OTHER_OPTION_RE.fullmatch(_plain(o))]
        return others[0] if len(others) == 1 else None
    if rule == "how_heard_synonym":
        # args = [stored text, company]: the one option that means the company's own site.
        if not args or not names_company_site(args[0]):
            return None
        return _how_heard_synonym_option(options, args[1] if len(args) > 1 else None)
    if rule == "company_site":
        # The one option naming the company's own site in a generic wording ("Company
        # website", "Careers page"); with two, the one equal to the stored text. A
        # company-named option ("DV Website") is never one (names_company_site).
        sites = [o for o in options if names_company_site(o)]
        if len(sites) > 1 and args:
            sites = [o for o in sites if _plain(o) == _plain(args[0])] or sites
        return sites[0] if len(sites) == 1 else None
    return None


def _picked(field, key, value, rule, args) -> Resolution:
    """Fill a list from a rule: now when the options are known, else (a react-select)
    by handing fill.py the rule to apply to the open menu."""
    if _is_choice(field):
        return _fill_choice(field, key, pick_option(rule, args, field.options))
    return Resolution(field, key, "fill", value=value, option_rule=rule, option_args=args)


def _degree_answer(field, key, answers, company, address_pieces) -> Resolution | None:
    """A stored bachelor's degree ("Bachelor's", or a full "B.S. ..." line) on a
    list: the stored text exactly, else the single option opening with "Bachelor"
    (Greenhouse's "Bachelor's Degree"); a react-select gets the same rule applied to
    its menu. A question about a completed degree takes only the one in-progress or
    expected option, else is asked. Any other degree, and any other kind of field, is
    the ordinary path's."""
    stored = str(answers.get(key) or "").strip()
    if not _BACHELOR_RE.match(_plain(stored)):
        return None
    label = _plain(f"{field.label} {field.placeholder}")
    if _COMPLETED_DEGREE_RE.search(label):
        if _graduation_passed(answers) is True:
            return _picked(field, key, stored, "degree_bachelor", [stored])
        graduated = _graduated(stored, date.today())
        if graduated is None:
            return Resolution(field, key, "ask", reason="degree finished or not is unknown")
        if not graduated:
            # Not finished: only a single in-progress option is true.
            return _picked(field, key, stored, "in_progress", [])
    if _is_choice(field):
        wanted = _plain(stored)
        exact = [o for o in field.options if _plain(o) == wanted]
        if len(exact) == 1:
            return Resolution(field, key, "fill", value=exact[0])
    return _picked(field, key, stored, "degree_bachelor", [stored])


def _how_heard_answer(
    field, key, answers, company, address_pieces
) -> Resolution | None:
    """When the stored answer is the company's site, a list takes the option that names the
    company's own website or careers page, and is asked when it has none (or two); a text box takes the stored
    answer, except a react-select (its options are unseen), which gets the rule that
    picks the menu's generic company-site option when the stored answer is one."""
    if not _is_choice(field):
        stored = str(answers.get(key) or "").strip()
        if field.kind == "text" and names_company_site(stored, company):
            return _picked(field, key, stored, "company_site", [stored])
        return None
    stored = str(answers.get(key) or "").strip().casefold()
    if not names_company_site(stored, company):
        return None  # the ordinary path: the option that is their answer, or ask
    sites = [o for o in field.options if names_company_site(o, company)]
    if len(sites) > 1:
        sites = [o for o in sites if o.strip().casefold() == stored] or sites
    if len(sites) == 1:
        return Resolution(field, key, "fill", value=sites[0])
    return how_heard_synonym_answer(field, key, answers, company) or Resolution(
        field, key, "ask", reason=_NO_OPTION
    )


# Words that, before "website" or "careers page", still mean the company's own site.
_SITE_OWNER_WORDS = ("company", "our", "corporate", "official", "employer", "the")
_SITE_NOUN = r"(?:web\s*site|careers?\s+(?:page|site|web\s*site|portal))"


def _how_heard_synonym_option(options: list[str], company: str | None) -> str | None:
    """The ONE option that means the company's own site or careers page: "Company Website",
    "Career Page", "Careers Page", "Company career site", "Website", "Our website", and
    "<Company> Careers Page", "<Company> Website" and "<company>.com" when `company` is known
    (its first word or whole name). Never
    Google, a job board, social media, a referral, an event or "Other". None when no option,
    or two, does."""
    owner = "|".join(re.escape(w) for w in _SITE_OWNER_WORDS)
    pattern = re.compile(rf"(?:(?:{owner})\s+)?{_SITE_NOUN}")
    named = None
    name = _alnum(company or "")
    if name:
        # The company's own name before "website" or "careers page" ("Anduril Website",
        # "Anduril Careers Page"), or its bare domain ("anduril.com"): the posting's own company,
        # so it is the company's own site. Another name ("DV" for another firm) never is.
        who = "|".join(re.escape(w) for w in {name, name.split()[0]})
        joined = "|".join(re.escape(w) for w in {name.replace(" ", ""), name.split()[0]})
        named = re.compile(
            rf"(?:{who})\s+(?:web\s*site|careers?\s+(?:page|site))|(?:www\s*)?(?:{joined})\s*com"
        )
    hits = [
        o
        for o in options
        if pattern.fullmatch(_alnum(o)) or (named and named.fullmatch(_alnum(o)))
    ]
    return hits[0] if len(hits) == 1 else None


def how_heard_synonym_answer(field, key, answers, company) -> Resolution | None:
    """A stored "company website" answer against a list that words it differently: the one
    synonym option (_how_heard_synonym_option), else None (the caller asks). Carries the rule
    so the click gate can recompute it from the stored answer."""
    stored = str(answers.get(key) or "").strip()
    if not _is_choice(field) or not names_company_site(stored):
        return None
    args = [stored, company or ""]
    option = pick_option("how_heard_synonym", args, field.options)
    if option is None:
        return None
    return Resolution(
        field, key, "fill", value=option, option_rule="how_heard_synonym", option_args=args
    )


# An "Other" how-heard option: "Other", "Other (please specify)", "Other - please
# specify", "Other:". Not "Other job board", "Other website", "Others", "Another".
_OTHER_OPTION_RE = re.compile(
    r"other(?:\s*(?:[(\-–—:,]\s*)?\(?\s*(?:please\s+)?(?:specify|explain)"
    r"(?:\s+(?:below|here))?\s*\)?)?\s*[:.]?"
)


_ANY_SITE_WORD_RE = re.compile(
    r"\b(?:web\s*site|careers?|career\s+(?:site|page)|jobs?\s+(?:site|page)|\.com)\b",
    re.IGNORECASE,
)


def _names_any_site(option: str, company: str | None) -> bool:
    """An option that names a website or careers page in any form, or the company
    itself: "Other" beside it would be untrue, so that list is asked."""
    if _ANY_SITE_WORD_RE.search(option):
        return True
    name = _plain(company or "")
    first = name.split()[0] if name else ""
    return any(
        w and re.search(rf"\b{re.escape(w)}\b", _plain(option))
        for w in {name, first}
    )


def _how_heard_other_answer(field, key, answers, company) -> Resolution | None:
    """Unattended only (2026-10-25): a how-heard list with no company-site
    option takes its single "Other" option, when the stored answer itself names the
    company's site (so "Other" is true). Anything else is the ordinary path's. The
    "If you selected Other" box is never filled here."""
    stored = str(answers.get(key) or "").strip()
    if not _is_choice(field):
        # A react-select whose menu is unseen: fill.py picks the company-site option, or
        # the one "Other" when the menu names no site (company_site_or_other).
        if field.kind == "text" and stored and names_company_site(stored, company):
            return Resolution(
                field,
                key,
                "fill",
                value=stored,
                option_rule="company_site_or_other",
                option_args=[stored, company or ""],
            )
        return None
    if any(
        names_company_site(o, company) or _names_any_site(o, company)
        for o in field.options
    ):
        return None
    if not stored or not names_company_site(stored, company):
        return None
    others = [o for o in field.options if _OTHER_OPTION_RE.fullmatch(_plain(o))]
    if len(others) != 1:
        return None
    return Resolution(field, key, "fill", value=others[0])


_NUMBER_ONLY_RE = re.compile(
    r"\b(?:numbers?|digits?|numeric(?:al)?)\s+only\b|\bonly\s+(?:a\s+)?(?:numbers?|digits?"
    r"|numeric)\b|\bno\s+(?:commas|symbols|currency|dollar)|\bsingle\s+(?:number|figure)\b"
)


def _salary_answer(field, key, answers, company, address_pieces) -> Resolution | None:
    """With the posting's midpoint in `answers` (salary_midpoint), the field's type
    decides: a number-only box gets the midpoint, a list the range holding it, a
    text box the stored range text (the ordinary path). Without a midpoint the
    stored text is the ordinary path's too."""
    midpoint = _stored_number(str(answers.get("salary_midpoint") or ""))
    if midpoint is None:
        return None
    text = f"{field.label} {field.placeholder}".casefold()
    if field.kind == "number" or _NUMBER_ONLY_RE.search(text):
        return Resolution(field, key, "fill", value=str(int(midpoint)))
    if _is_choice(field):
        option = _range_option(midpoint, field.options)
        return Resolution(field, key, "fill", value=option) if option else None
    return None


_DEFERRED_PAY_RE = re.compile(r"\bdeferred\b|\bnon[\s-]*compete\b|\bnoncompete\b")
# A pay question that wants a rate or a share, not the annual dollars the candidate stated: an
# hourly, monthly or weekly figure, or a percent of base. Their $85,000 / $15,000 would be
# the wrong unit there, so it is asked.
_PAY_OTHER_UNIT_RE = re.compile(
    r"\b(?:hourly|monthly|weekly|bi[\s-]?weekly|daily|percent\w*)\b"
    r"|\bper\s+(?:hour|month|week|day)\b|/\s*(?:hr|hour|mo|month|wk|week)\b|%"
)


def _standing_pay_answer(field: FieldSpec, key: str) -> Resolution | None:
    """The candidate's pay (standing salary, bonus), the unattended lane only: a
    number-only box gets the digits ("85000", "15000"), a text box the text ("$85,000
    base plus $15,000 bonus", "$15,000"), a salary list the one range holding $85,000
    (never the posting's own midpoint). A bonus list is None (asked), and so is a salary
    list no single range holds. Deferred compensation, a non-compete and a pay question
    in another unit (hourly, a percent) are the candidate's to answer, so they stay asked."""
    if field.kind == "textarea":
        return None
    text = f"{field.label} {field.placeholder}".casefold()
    if _DEFERRED_PAY_RE.search(text):
        return Resolution(
            field, key, "ask", reason="deferred pay or a non-compete — answer by hand"
        )
    if _PAY_OTHER_UNIT_RE.search(text):
        return Resolution(
            field, key, "ask", reason="pay asked in another unit — answer by hand"
        )
    salary = key == "salary_expectation"
    standing = _standing()
    amount = standing.salary if salary else standing.bonus
    if amount is None:
        return None
    if _is_choice(field):
        if not salary:
            return None
        return _fill_choice(field, key, _range_option(amount, field.options))
    if field.kind == "number" or _NUMBER_ONLY_RE.search(text):
        return Resolution(field, key, "fill", value=str(amount))
    return Resolution(
        field, key, "fill", value=standing.salary_text if salary else standing.bonus_text
    )


def _pronouns_answer(field: FieldSpec) -> Resolution | None:
    """The standing pronouns for a required pronouns question (the unattended lane only). A list
    takes the one matching option (pick_option "pronouns"), a react-select gets the
    rule applied to its open menu, a text box the stored text. One box of a checkbox
    group is checked when its own text is the standing pronouns; every other box of the group stays
    asked. None when the field is none of these."""
    value = _standing().pronouns
    matcher = _pronouns_option_re(value)
    if matcher is None:
        return None
    if field.kind == "checkbox":
        own = field.label.partition(CHECKBOX_TITLE_SEP)[0]
        if matcher.fullmatch(_plain(own)):
            return Resolution(field, "pronouns", "check", reason=f"pronouns: {value}")
        return None
    if field.kind in (*_CHOICE_KINDS, "text"):
        return _picked(field, "pronouns", value, "pronouns", [])
    return None


def _desired_job_type_answer(
    field, key, answers, company, address_pieces
) -> Resolution | None:
    """The stored job type. A list takes the one option that says it."""
    stored = str(answers.get(key) or "").strip()
    if not stored:
        return None
    if not _is_choice(field):
        return Resolution(field, key, "fill", value=stored)
    wanted = re.sub(r"[\s-]+", " ", _plain(stored))
    hits = [o for o in field.options if re.sub(r"[\s-]+", " ", _plain(o)) == wanted]
    if not hits and wanted == "full time":
        hits = [
            o
            for o in field.options
            if re.search(r"\bfull[\s-]*time\b", _plain(o))
            and not re.search(r"\b(?:part|not|non)\b", _plain(o))
        ]
    return _fill_choice(field, key, hits[0] if len(hits) == 1 else None)


# Pieces of an address other than the street: a form that has any of these asks for
# the street separately, so a plain "Address" box is just the street.
_ADDRESS_OTHER_PIECES = frozenset({"city", "bare_city", "state", "zip"})


def _address_street_answer(
    field, key, answers, company, address_pieces
) -> Resolution | None:
    """ "Address" with no other address box in the form is one box for all of it:
    "street, city, state zip". Any part not stored and it is asked. A street box
    beside city, state or zip boxes takes the street alone."""
    if (
        address_piece(field) != "whole"
        or address_pieces & _ADDRESS_OTHER_PIECES
        or field.kind not in ("text", "textarea")
    ):
        return None
    parts = {
        k: str(answers.get(k) or "").strip()
        for k in ("address_street", "address_city", "address_state", "address_zip")
    }
    missing = [k for k, v in parts.items() if not v]
    if missing:
        return Resolution(
            field, key, "ask", reason=f"no stored answer for '{missing[0]}'"
        )
    value = (
        f"{parts['address_street']}, {parts['address_city']}, "
        f"{parts['address_state']} {parts['address_zip']}"
    )
    return Resolution(field, key, "fill", value=value)


def _state_code(text: str) -> str | None:
    """The two-letter code a state is spelled as ("Georgia", "GA", "GA - Georgia",
    "Georgia (GA)"), or None when it is not one state spelled either way."""
    codes = set()
    for part in re.split(r"\s*[-–,()]\s*", _plain(text).rstrip(".")):
        part = part.strip().rstrip(".")
        if not part:
            continue
        code = _US_STATES.get(part, part)
        if code not in _US_POSTAL_CODES:
            return None
        codes.add(code)
    return codes.pop() if len(codes) == 1 else None


def _address_state_answer(
    field, key, answers, company, address_pieces
) -> Resolution | None:
    """A state list spells the state by name or by code; the stored one is either.
    The one option that is the stored state is taken."""
    stored = str(answers.get(key) or "").strip()
    code = _state_code(stored)
    if code is None or not _is_choice(field):
        return None
    hits = [o for o in field.options if _state_code(o) == code]
    return (
        _fill_choice(field, key, hits[0] if len(hits) == 1 else None) if hits else None
    )


# A notice-period list's option that says none is required: "None", "No notice
# required", "Immediately", "0 days", "0 weeks". "None of the above" is no answer, and
# an option that negates one ("Not immediately") is the opposite of it.
_NO_NOTICE_OPTION_RE = re.compile(
    r"\bno\s+notice\b|\bnone\b(?!\s+of\b)|\bimmediate(?:ly)?\b"
    r"|\b(?:0|zero)\s*(?:days?|weeks?|months?)\b|^0$"
)
_NOTICE_NEGATION_RE = re.compile(r"\b(?:not|never|cannot)\b|n['’]t\b")


def _notice_period_answer(
    field, key, answers, company, address_pieces
) -> Resolution | None:
    """The stored "None" (2026-10-26: no notice period is required). A list
    takes the one option that says none, else it is asked (zero or two options);
    a number box takes 0, a text box the stored word. Any other stored notice
    ("2 weeks") is the ordinary path's."""
    if str(answers.get(key) or "").strip().casefold() != "none":
        return None
    if _is_choice(field):
        hits = [
            o
            for o in field.options
            if _NO_NOTICE_OPTION_RE.search(_plain(o))
            and not _NOTICE_NEGATION_RE.search(_plain(o))
        ]
        return _fill_choice(field, key, hits[0] if len(hits) == 1 else None)
    if field.kind == "number":
        return Resolution(field, key, "fill", value="0")
    return None


# A "what type of sponsorship" list's option that says none is needed: "N/A", "Not
# applicable", "None", "No sponsorship needed". "None of the above" is no answer.
_NO_SPONSORSHIP_OPTION_RE = re.compile(
    r"(?<![a-z])n\s?/\s?a(?![a-z])|\bnot\s+applicable\b|\bnone\b(?!\s+of\b)"
    r"|\bno\s+sponsorship\b"
)
_SPONSORSHIP_TYPE_NA = "N/A"


def _sponsorship_type_answer(
    field, key, answers, company, address_pieces
) -> Resolution | None:
    """The type of sponsorship a follow-up asks for is N/A when none is needed.
    resolve() puts the N/A in place of a missing answer only when the stored
    sponsorship is No (unattended lane); any other stored type is the ordinary
    path's. A list takes the one option that says none is needed, else it is asked;
    only a text box or textarea is typed the N/A."""
    stored = str(answers.get(key) or "").strip()
    if stored.casefold() != _SPONSORSHIP_TYPE_NA.casefold():
        return None
    if _is_choice(field):
        hits = [o for o in field.options if _NO_SPONSORSHIP_OPTION_RE.search(_plain(o))]
        return _fill_choice(field, key, hits[0] if len(hits) == 1 else None)
    if field.kind in ("text", "textarea"):
        return Resolution(field, key, "fill", value=_SPONSORSHIP_TYPE_NA)
    return Resolution(field, key, "ask", reason=f"a {field.kind} field cannot take N/A")


# The candidate's pay (standing salary and bonus, [standing_answers] in the search
# preferences). posting_answers merges the posting's own range into the unattended
# lane's answers, which would win over any stored text, so _standing_pay_answer reads
# the standing values directly: a number box gets the digits, a text box the text. An
# unset salary or bonus is not answered (the field is asked). The drift test
# (tests/test_standing_answers_drift.py) compares them with the facts file when one exists.


def _pronouns_option_re(pronouns: str) -> re.Pattern[str] | None:
    """Matches an option that is the standing pronouns: for "He/Him/His", "He/Him/His",
    "he/him", "He / Him", "He" (with a trailing aside or the word "pronouns"). "He/They"
    and "He/Him/They" are not it. None when no pronouns are set."""
    parts = [_plain(p) for p in re.split(r"[/,]", pronouns) if _plain(p)]
    if not parts:
        return None
    tail = ""
    for part in reversed(parts[1:]):
        tail = rf"(?:\s*[/,-]\s*{re.escape(part)}{tail})?"
    return re.compile(
        re.escape(parts[0]) + tail + r"(?:\s*\([^)]*\))?(?:\s+pronouns?)?[\s.]*"
    )


def _autoapply_rule_answers() -> dict[str, str]:
    """The candidate's standing answers keyed like classify() keys (onsite_ok, years of
    experience, camera, notice period, pronouns, government employment, military service):
    set values only, so an unset standing answer leaves its field asked (fail closed)."""
    return _standing().rule_answers()


_SPECIAL_ANSWERS = {
    "government_employment": _yes_no_answer,
    "military_service": _yes_no_answer,
    "defense_work": _yes_no_answer,
    "onsite_ok": _yes_no_answer,
    "prior_relationship": _yes_no_answer,
    "referred": _yes_no_answer,
    "years_experience": _count_answer,
    "years_since_graduation": _count_answer,
    "years_ma_experience": _count_answer,
    "camera_on": _yes_no_answer,
    "notice_period": _notice_period_answer,
    "sponsorship_type": _sponsorship_type_answer,
    "gpa": _gpa_answer,
    "field_of_study": _field_of_study_answer,
    "degree": _degree_answer,
    "how_heard": _how_heard_answer,
    "salary_expectation": _salary_answer,
    "desired_job_type": _desired_job_type_answer,
    "address_street": _address_street_answer,
    "address_state": _address_state_answer,
}


def _plain(text: str) -> str:
    """An option's text for comparing: lower case, one space, curly quotes
    straight."""
    return " ".join(str(text or "").casefold().replace("’", "'").split())


# --- Place names ---------------------------------------------------------------
#
# A stored place ("Atlanta, Georgia", "United States") is often listed under a
# different spelling of the same place: "Atlanta, GA, USA", "United States of
# America". For the location and country keys only, same_place() treats two
# spellings as one place when they are EQUAL after a small, fixed rewrite. It is
# an equality test, never a substring or fuzzy one, and it only ever ADDS a way
# to match an option; it never removes one. Anything it cannot read exactly
# (a part it does not know, a stray comma) is simply not equal to anything.

PLACE_KEYS = frozenset({"location", "country"})

# The posting's own city (posting_answers): where they would work. A form lists it as
# "New York, New York, United States" for the stored "New York, NY", so it is matched
# as a place too.
JOB_PLACE_KEYS = frozenset({"work_location", "desired_location"})


def is_place_key(key: str | None) -> bool:
    """Whether `key` names a place that same_place() may match by spelling."""
    return key in PLACE_KEYS or key in JOB_PLACE_KEYS


# Whole strings that name the United States, in a country list.
_US_NAMES = frozenset(
    {"united states", "united states of america", "usa", "u.s.", "u.s.a.", "us"}
)

# What an option may append after a US state: a country, in these spellings only.
_US_TRAILERS = frozenset({"usa", "united states", "united states of america"})

_US_STATES = {
    "alabama": "al", "alaska": "ak", "arizona": "az", "arkansas": "ar",
    "california": "ca", "colorado": "co", "connecticut": "ct", "delaware": "de",
    "district of columbia": "dc", "florida": "fl", "georgia": "ga", "hawaii": "hi",
    "idaho": "id", "illinois": "il", "indiana": "in", "iowa": "ia", "kansas": "ks",
    "kentucky": "ky", "louisiana": "la", "maine": "me", "maryland": "md",
    "massachusetts": "ma", "michigan": "mi", "minnesota": "mn", "mississippi": "ms",
    "missouri": "mo", "montana": "mt", "nebraska": "ne", "nevada": "nv",
    "new hampshire": "nh", "new jersey": "nj", "new mexico": "nm", "new york": "ny",
    "north carolina": "nc", "north dakota": "nd", "ohio": "oh", "oklahoma": "ok",
    "oregon": "or", "pennsylvania": "pa", "rhode island": "ri", "south carolina": "sc",
    "south dakota": "sd", "tennessee": "tn", "texas": "tx", "utah": "ut",
    "vermont": "vt", "virginia": "va", "washington": "wa", "west virginia": "wv",
    "wisconsin": "wi", "wyoming": "wy",
}  # fmt: skip
_US_POSTAL_CODES = frozenset(_US_STATES.values())
# The state names alone, for callers that must tell "Georgia" the state from a city.
US_STATE_NAMES = frozenset(_US_STATES)

_COMMA_RE = re.compile(r"\s*,\s*")

# The one city whose list spelling differs from the usual "<city>, <state>": Ashby's
# location box offers "New York City, New York, United States" and never
# "New York, New York, United States". Only this pair, only inside New York state.
_NYC_LONG = "new york city"
_NYC_SHORT = "new york"


def _place_parts(text: str) -> tuple[str, bool]:
    """(canonical place, whether a trailing United States was spelled out).

    Case, runs of whitespace and the space around commas do not matter. A whole
    string that names the United States becomes "united states". Otherwise, for
    "<place>, <US state>, <USA | United States | United States of America>" the
    country is dropped (and remembered), and a trailing US state name becomes its
    postal code, so "Atlanta, Georgia" and "Atlanta, GA, USA" both read
    "atlanta, ga". A single word is never rewritten ("Georgia" stays "georgia",
    the country), and an empty part makes the whole string unreadable ("")."""
    folded = _COMMA_RE.sub(", ", " ".join(str(text or "").split()).casefold())
    if folded in _US_NAMES:
        return "united states", False
    parts = folded.split(", ")
    if not all(parts):
        return "", False
    has_country = False
    if (
        len(parts) >= 3
        and parts[-1] in _US_TRAILERS
        and (parts[-2] in _US_STATES or parts[-2] in _US_POSTAL_CODES)
    ):
        parts.pop()
        has_country = True
    if len(parts) >= 2 and parts[-1] in _US_STATES:
        parts[-1] = _US_STATES[parts[-1]]
    if len(parts) == 2 and parts[0] == _NYC_LONG and parts[1] == "ny":
        parts[0] = _NYC_SHORT  # Ashby's location list names the city "New York City"
    return ", ".join(parts), has_country


def same_place(answer: str, option: str) -> bool:
    """Whether `option` names the same place as the stored `answer`: equal after
    _place_parts, with a trailing United States allowed on the option when the
    answer has none (never the other way round). Not for use on any key but
    PLACE_KEYS: "Georgia" the country is not "Georgia" the state, and a list of
    anything else has no business being rewritten."""
    want, want_country = _place_parts(answer)
    have, have_country = _place_parts(option)
    if not want or want != have:
        return False
    return have_country or not want_country


def _match_option(
    expected: str, options: list[str], key: str | None = None
) -> str | None:
    """Match `expected` against `options`: exact case-insensitive first, then
    (for a place key only: PLACE_KEYS) the one option that names the same place
    (same_place), then a unique case-insensitive substring match, then a close
    fuzzy match (_fuzzy_match). Fail closed: None whenever 0 or >1 options
    plausibly match — the caller asks instead of guessing."""
    expected_cf = expected.strip().casefold()

    for option in options:
        if option.strip().casefold() == expected_cf:
            return option

    if is_place_key(key):
        same = [option for option in options if same_place(expected, option)]
        if len(same) == 1:
            return same[0]
        if same:
            # Two options name the answer's place: neither is the answer.
            return None

    substring_matches = [
        option for option in options if expected_cf in option.strip().casefold()
    ]
    if len(substring_matches) == 1:
        return substring_matches[0]
    if substring_matches:
        # >1 substring hits is real ambiguity — never let the fuzzy tier
        # break the tie.
        return None

    return _fuzzy_match(expected_cf, options)


# Fuzzy-tier acceptance: the best option must clear this similarity AND beat
# the runner-up by the margin, otherwise we fall back to "ask".
_FUZZY_ACCEPT = 0.85
_FUZZY_MARGIN = 0.05


def _fuzzy_match(expected_cf: str, options: list[str]) -> str | None:
    """Snap a stored answer onto a legal option despite typos/paraphrase
    (e.g. "authorised" -> "Authorized"). Unlike AIHawk's always-pick-best,
    this is fail-closed: a low or contested best score returns None."""
    best_ratio, second_ratio, best_option = 0.0, 0.0, None
    for option in options:
        ratio = difflib.SequenceMatcher(
            None, expected_cf, option.strip().casefold()
        ).ratio()
        if ratio > best_ratio:
            best_ratio, second_ratio, best_option = ratio, best_ratio, option
        elif ratio > second_ratio:
            second_ratio = ratio
    if best_ratio < _FUZZY_ACCEPT or best_ratio - second_ratio < _FUZZY_MARGIN:
        return None
    return best_option


# --- A residence question whose list is made of countries ------------------------
#
# "Where are you currently located?" is sometimes a list of ~200 countries, and
# the stored city ("Atlanta, Georgia") matches none of them: "Georgia" is the
# country, and a fuzzy match onto it would be wrong. Such a question is really
# asking for the country, so it may take the stored country instead, but only
# when all of these hold:
#   - the field is a location field and its label asks where the applicant is
#     (keys.asks_where_you_are), not which office the job is in;
#   - a country is stored;
#   - the list shows no sign of being about cities: no option comes near the
#     stored city (_comes_near), so a list that names Atlanta in any form is left
#     to the city answer, and when that is ambiguous the field is asked about;
#   - exactly one option IS the country (_country_option): equal to it, or the
#     same place spelled another way. Never a substring or a fuzzy match.
# A react-select hides its options until it is open, so resolve() only carries
# the country along (Resolution.fallback_value) and fill.py applies the same
# rule to the open menu.


def _residence_country(
    field: FieldSpec, key: str, answers: dict[str, str]
) -> str | None:
    """The stored country, when `field` is a residence question it may answer
    (see above), else None."""
    if key != "location" or not asks_where_you_are(field):
        return None
    country = answers.get("country")
    if not isinstance(country, str) or not country.strip():
        return None
    return country.strip()


def _comes_near(answer: str, options: list[str]) -> bool:
    """Whether `answer` is near any of `options`: one spells it exactly, names
    the same place, contains it, is a close fuzzy match for it, or contains its
    city (the part before the first comma) as a whole word ("Atlanta (Hybrid)"
    for "Atlanta, Georgia"). Any of these means the list is made of places like
    the answer, and the stored city, not the country, is what it wants."""
    answer_cf = answer.strip().casefold()
    option_cfs = [option.strip().casefold() for option in options]
    if answer_cf in option_cfs:
        return True
    if any(same_place(answer, option) for option in options):
        return True
    if any(answer_cf in option_cf for option_cf in option_cfs):
        return True
    for option_cf in option_cfs:
        ratio = difflib.SequenceMatcher(None, answer_cf, option_cf).ratio()
        if ratio >= _FUZZY_ACCEPT:
            return True
    city = answer_cf.split(",")[0].split()
    if not city:
        return False
    city_re = re.compile(r"(?<!\w)" + r"\s+".join(map(re.escape, city)) + r"(?!\w)")
    return any(city_re.search(" ".join(option_cf.split())) for option_cf in option_cfs)


def _country_option(location: str, country: str, options: list[str]) -> str | None:
    """The one option that is `country`, for a residence question the stored
    `location` matched nothing in, or None: when the list comes near the
    location, when no option or two or more are the country. Equality only:
    the same text ignoring case, or the same place (same_place)."""
    if _comes_near(location, options):
        return None
    country_cf = country.strip().casefold()
    hits = [
        option
        for option in options
        if option.strip().casefold() == country_cf or same_place(country, option)
    ]
    return hits[0] if len(hits) == 1 else None


def values_match(expected: str, readback: str) -> bool:
    """True if `readback` (what the browser reads after filling) matches
    `expected` (what we asked it to fill), tolerating whitespace/case
    differences and phone-number formatting differences."""
    if not readback.strip() and expected.strip():
        return False

    norm_expected = _WHITESPACE_RE.sub(" ", expected).strip().casefold()
    norm_readback = _WHITESPACE_RE.sub(" ", readback).strip().casefold()
    if norm_expected == norm_readback:
        return True

    expected_digits = "".join(_DIGITS_RE.findall(expected))
    readback_digits = "".join(_DIGITS_RE.findall(readback))
    if len(expected_digits) >= 7 and len(readback_digits) >= 7:
        return expected_digits == readback_digits

    return False
