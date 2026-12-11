"""Voluntary self-identification questions answered from the student's own choices.

Setup stores five optional answers (gender, race_ethnicity, hispanic_latino, veteran_status,
disability_status). Each defaults to "Decline", stored as no row at all, and the unattended
lane then declines as it always did (solve._decline_demographic). When the student chose a
real answer, this module names the ONE option of the form's list whose meaning equals it.

Rules, all strict (zero or several matches means None and the caller declines):

  * gender: whole-option equality ("Male"/"Man", "Female"/"Woman", "Non-binary"). Never a
    bare Yes/No, never a transgender or sexual-orientation question.
  * race_ethnicity: whole-option equality on the category. A list that spells "Not Hispanic
    or Latino" into any option needs a stored hispanic_latino; the "(Not Hispanic or Latino)"
    options match only a stored No.
  * hispanic_latino: a bare Yes/No list, only behind a Hispanic/Latino label.
  * veteran_status: an option that says "protected veteran" outright, or "not a protected
    veteran". "I am not a veteran" is a different fact and is never picked for it.
  * disability_status: an option that opens "No"/"Yes" or "I do (not) have" and names a
    disability. A bare Yes/No is never picked (it may be an accommodation question).

Pure: no DB, no network. Checkbox groups are not handled here.
"""

from __future__ import annotations

import re

from jobhunt.apply_assist.schema import FieldSpec, Resolution

RULE = "self_id"
KEYS = frozenset({"gender", "race_ethnicity", "veteran_status", "disability_status"})
DECLINE = "Decline"

GENDER_CHOICES = ("Male", "Female", "Non-binary")
RACE_CHOICES = (
    "American Indian or Alaska Native", "Asian", "Black or African American",
    "Hispanic or Latino", "Native Hawaiian or Other Pacific Islander", "White",
    "Two or more races",
)
HISPANIC_CHOICES = ("Yes", "No")
VETERAN_CHOICES = ("Not a protected veteran", "Protected veteran")
DISABILITY_CHOICES = ("No", "Yes")
CHOICES = {
    "gender": GENDER_CHOICES,
    "race_ethnicity": RACE_CHOICES,
    "hispanic_latino": HISPANIC_CHOICES,
    "veteran_status": VETERAN_CHOICES,
    "disability_status": DISABILITY_CHOICES,
}

_DECLINE_VERB = (
    r"(?:answer|disclose|say|identify|self[\s-]*identify|respond|state|provide|specify"
    r"|share|report|reply)"
)
_DECLINE_RE = re.compile(
    r"\bdeclin(?:e[sd]?|ing)\b|\b(?:do\s+not|don't)\s+(?:wish|want|choose)\s+to\s+"
    + _DECLINE_VERB
    + r"|\b(?:prefer|choose|elect)\s+not\s+to\b|\brather\s+not\b"
)
# Labels that are about something else than the one fact a stored answer states.
_OTHER_QUESTION_RE = re.compile(
    r"transgender|\btrans\b|sexual|orientation|lgbt|pronoun|spouse|dependent|accommodat"
    r"|family|partner|parent|household|relative|child|widow|surviving|interviewer|mentor"
    r"|prefer|assigned at birth|legal (?:gender|sex)|mother|father|sibling|guardian|friend"
    r"|manager|colleague|team member"
)
# Only a question about the applicant is answered from a stored choice: it addresses them
# ("you", "your", "I am") or is a bare standard heading ("Gender", "Race/Ethnicity", ...).
# A positive allowlist of label forms, matched on the words of the field's own label.
_NOUN = (
    r"(?:gender(?: identity)?|sex|race(?: (?:and |or )?ethnicity)?|ethnicity"
    r"|(?:protected )?veteran(?: status)?|disability(?: status)?)"
)
_RACE_CAT = (
    r"(?:american indian(?: or alaska native)?|alaska native|asian|black(?: or african american)?"
    r"|african american|native hawaiian(?: or (?:other )?pacific islander)?|pacific islander"
    r"|white|caucasian|hispanic(?: or latino)?|latino|latina|latinx|two or more races)"
)
# What may follow "identify as": a self-ID noun or category and nothing more.
_IDENT = (
    rf"(?:(?:an? )?(?:male|female|man|woman|non binary|nonbinary|spanish origin|{_RACE_CAT}"
    r"|(?:protected )?veteran|person with a disability)"
    rf"|having a disability|(?:a )?member of (?:the )?{_RACE_CAT})(?: optional)?"
)
# A placeholder that is only a prompt ("Select...") says nothing about who is asked about.
_GENERIC_PLACEHOLDER_RE = re.compile(
    r"(?:please )?(?:select|choose|pick)(?: one| an option| an answer)?|none|n a|optional"
)
_APPLICANT_LABEL_RE = re.compile(
    rf"(?:(?:please )?(?:select )?(?:voluntary )?(?:self identification )?(?:of )?(?:your )?{_NOUN}"
    r"(?: (?:voluntary|optional|required|self identification|one))*"
    r"|are you an? (?:protected )?veteran"
    r"|do you have an? disabilit(?:y|ies)"
    rf"|do you identify as {_IDENT}"
    r"|how do you identify"
    rf"|what is your {_NOUN}"
    rf"|i identify as {_IDENT})"
)
_YOUR_OTHER_RE = re.compile(rf"\byour\s+(?!{_NOUN}\b)")
_HISPANIC_LABEL_RE = re.compile(
    r"^(?:are you |do you (?:identify as |consider yourself )?|is your ethnicity )?"
    r"(?:of )?(?:hispanic|latin[oax])(?:\s*(?:/|or|,)\s*(?:hispanic|latin[oax]))?"
    r"(?: (?:or|/) (?:spanish origin|latin[oax]))?(?: origin| descent| ethnicity)?\??$"
)
_NOT_HISPANIC_RE = re.compile(
    r"\s*[\(\[,\-–—:]?\s*\(?\s*not\s+(?:of\s+)?hispanic(?:\s*(?:/|or)\s*latin[oax])?\s*\)?\]?\s*$"
)
_PRONOUN_PAREN_RE = re.compile(r"\s*\((?:he|she|they)\b[^)]*\)")

_RACE_BASES = {
    "American Indian or Alaska Native": re.compile(
        r"(?:american indian|alaska(?:n)? native)(?:\s*(?:or|and|/|,)\s*(?:alaska(?:n)? native|american indian))?"
    ),
    "Asian": re.compile(r"asian"),
    "Black or African American": re.compile(
        r"black(?:\s*(?:or|/|and)\s*african[\s-]american)?|african[\s-]american"
    ),
    "Hispanic or Latino": re.compile(r"hispanic(?:\s*(?:or|/|and)\s*latin[oax])?|latin[oax]"),
    "Native Hawaiian or Other Pacific Islander": re.compile(
        r"native hawaiian(?:\s*(?:or|/|and)\s*(?:other\s*)?pacific islander)?|pacific islander"
    ),
    "White": re.compile(r"white|caucasian"),
    "Two or more races": re.compile(
        r"(?:two|2) or more(?: races| ethnicities)?|multi[\s-]?racial|more than one race"
    ),
}
_GENDER_OPTIONS = {
    "Male": re.compile(r"male|man"),
    "Female": re.compile(r"female|woman"),
    "Non-binary": re.compile(
        r"non[\s-]?binary(?:\s*/\s*(?:genderqueer|gender non[\s-]?conforming))?"
    ),
}
_NOT_PROTECTED_RE = re.compile(r"\bnot\s+(?:a\s+)?protected\s+veteran\b")
_PROTECTED_RE = re.compile(
    r"^(?:yes,?\s+)?(?:i\s+(?:am|identify\s+as)\s+(?:a\s+|an\s+|one\s+or\s+more\s+of\s+the\s+"
    r"classifications\s+of\s+)?)?protected\s+veterans?$"
)
# Whole-option wordings (words only, case and punctuation ignored) of the standard
# disability answers (CC-305 and its common variants). Anything else, such as "...and will
# require an accommodation", "...but have a record of one" or "No answer regarding
# disability", is not the fact the student stored and is left for them.
_DISABILITY_YES_RE = re.compile(
    r"(?:yes )?i (?:do )?have a disability"
    r"(?: or (?:previously |have )?had (?:a disability|one)(?: in the past)?)?"
)
_DISABILITY_NO_RE = re.compile(
    r"(?:no )?i (?:do not|don't|dont) have a disability"
    r"(?: and (?:have not|haven't|havent) had (?:one|a disability)(?: in the past)?)?"
)
_NEGATION_RE = re.compile(r"\bnot\b|n't\b|\bnever\b")
# A question whose own wording is negated, or that says what its Yes or No means, can turn a
# true stored answer into a false one: it is never answered from a stored choice (the lane
# declines or leaves it to the student). Mirrors provenance._INSTRUCTED_RE for dry fills.
_TWISTED_LABEL_RE = re.compile(
    r"\bnot\b|n't\b|\bnever\b|\bno\b|\bnon[- ]|\bneither\b|\bnor\b|\bwithout\b"
    r"|\bexcept\b|\bother than\b|\bunless\b"
    r"|\b(?:select|answer|choose|mark|check|enter|respond|pick|say|indicate|put|click)\s+"
    r"[\"'\u201c\u2018]?(?:yes|no)\b|\b(?:yes|no)[\"'\u201d\u2019]?\s*(?:=|means\b)"
)
# Whole-option form of "not a protected veteran" (a second negation or any extra clause is
# not this fact).
_NOT_PROTECTED_FULL_RE = re.compile(
    r"^(?:i\s+(?:am|identify\s+as)\s+)?(?:a\s+)?not\s+(?:a\s+)?protected\s+veterans?$"
)


def _words(text: object) -> str:
    """Lowercase words and apostrophes only: punctuation and spacing ignored."""
    plain = str(text or "").casefold().replace("’", "'")
    return " ".join(re.sub(r"[^a-z' ]+", " ", plain).split())


def _plain(text: object) -> str:
    plain = " ".join(str(text or "").casefold().replace("’", "'").split())
    return plain.replace("*", " ").replace("✱", " ").strip(" .")


def _about_applicant(raw_label: str) -> bool:
    """Whether the field's own label is one of the allowed forms that ask about the
    applicant. A possessive ("'s") or "your" before anything but a self-ID noun is another
    person's question, and anything not on the list is left for the student."""
    plain = str(raw_label or "").casefold().replace("’", "'")
    if re.search(r"'s\b|\bs'", plain):
        return False
    words = " ".join(re.sub(r"[^a-z' ]+", " ", plain).split())
    if _YOUR_OTHER_RE.search(words):
        return False
    return bool(_APPLICANT_LABEL_RE.fullmatch(words)) or bool(_HISPANIC_LABEL_RE.match(_plain(raw_label)))


def _applicant_field(field: FieldSpec) -> bool:
    """The label, and the placeholder when it says more than a prompt, both ask about the
    applicant."""
    if not _about_applicant(field.label):
        return False
    hint = " ".join(re.sub(r"[^a-z ]+", " ", str(field.placeholder or "").casefold()).split())
    return not hint or bool(_GENERIC_PLACEHOLDER_RE.fullmatch(hint)) or _about_applicant(hint)


def _split_race(option: str) -> tuple[str, str] | None:
    """(category, "not" | "") of a race option, or None for one that is no single category."""
    text = _plain(option)
    qualifier = ""
    if _NOT_HISPANIC_RE.search(text):
        text, qualifier = _NOT_HISPANIC_RE.sub("", text).strip(" -–—,:()"), "not"
    if "hispanic" in text and qualifier:
        return None
    for category, pattern in _RACE_BASES.items():
        if pattern.fullmatch(text):
            return category, qualifier
    return None


def _is_decline(option: str) -> bool:
    return bool(_DECLINE_RE.search(_plain(option)))


def _yes_no(options: list[str], word: str) -> str | None:
    hits = [o for o in options if _plain(o) == word.casefold()]
    return hits[0] if len(hits) == 1 else None


def _only_yes_no(options: list[str]) -> bool:
    rest = [_plain(o) for o in options if not _is_decline(o)]
    return sorted(rest) == ["no", "yes"]


def _pick_gender(stored: str, options: list[str]) -> str | None:
    wanted = _GENDER_OPTIONS.get(stored)
    if wanted is None:
        return None
    hits = [o for o in options if wanted.fullmatch(_PRONOUN_PAREN_RE.sub("", _plain(o)))]
    return hits[0] if len(hits) == 1 else None


def _pick_race(stored: str, hispanic: str, options: list[str]) -> str | None:
    if stored not in RACE_CHOICES:
        return None
    parsed = [(o, _split_race(o)) for o in options if not _is_decline(o)]
    bundled = any(p and p[1] == "not" for _, p in parsed)
    if bundled and hispanic not in HISPANIC_CHOICES:
        return None  # the list asks two things at once and only one is stored
    if stored == "Hispanic or Latino" and hispanic == "No":
        return None  # the stored answers disagree
    hits = []
    for option, split in parsed:
        if split is None or split[0] != stored:
            continue
        if split[1] == "not" and hispanic != "No":
            continue
        hits.append(option)
    return hits[0] if len(hits) == 1 else None


def _pick_veteran(stored: str, options: list[str]) -> str | None:
    hits = []
    for option in options:
        text = _words(option)
        if _is_decline(option):
            continue
        negated = bool(_NOT_PROTECTED_RE.search(text))
        if stored == "Not a protected veteran" and negated:
            if _NOT_PROTECTED_FULL_RE.match(text):
                hits.append(option)
        elif stored == "Protected veteran" and not negated and _PROTECTED_RE.match(text):
            hits.append(option)
    return hits[0] if len(hits) == 1 else None


def _pick_disability(stored: str, options: list[str]) -> str | None:
    want = _DISABILITY_NO_RE if stored == "No" else _DISABILITY_YES_RE if stored == "Yes" else None
    if want is None:
        return None
    hits = [o for o in options if not _is_decline(o) and want.fullmatch(_words(o))]
    return hits[0] if len(hits) == 1 else None


def pick(key: str, stored: str, hispanic: str, label_hispanic: str, options: list[str]) -> str | None:
    """The one option of `options` that says what the stored `key` answer says. None when
    the options make no such unique pick (the caller then declines). `label_hispanic` is "1"
    when the label is a Hispanic/Latino question, which a bare Yes/No list answers from the
    stored hispanic_latino."""
    if key == "race_ethnicity" and label_hispanic == "1" and _only_yes_no(options):
        return _yes_no(options, hispanic.casefold()) if hispanic in HISPANIC_CHOICES else None
    if key == "gender":
        return _pick_gender(stored, options)
    if key == "race_ethnicity":
        return _pick_race(stored, hispanic, options)
    if key == "veteran_status":
        return _pick_veteran(stored, options)
    if key == "disability_status":
        return _pick_disability(stored, options)
    return None


def _stored(answers: dict[str, str], key: str) -> str:
    """The student's stored value for `key` when it is one of the real choices, else ""
    (Decline, missing, or anything the form could not have written)."""
    text = str(answers.get(key) or "").strip()
    for choice in CHOICES.get(key, ()):
        if text.casefold() == choice.casefold():
            return choice
    return ""


def answer(field: FieldSpec, key: str, answers: dict[str, str]) -> Resolution | None:
    """The resolution that answers a voluntary self-identification question with the
    student's own choice, or None (the caller declines as before) when no real choice is
    stored, the label is another question, or the options do not name exactly one pick.
    A react-select (kind text, options unseen) gets the rule `self_id`, applied to its menu
    by fill.py, which falls back to the decline option when the rule names none."""
    if key not in KEYS or field.kind not in ("select", "radio", "text"):
        return None
    label = _plain(f"{field.label} {field.placeholder}")
    asks_hispanic = key == "race_ethnicity" and bool(_HISPANIC_LABEL_RE.match(_plain(field.label)))
    hispanic = _stored(answers, "hispanic_latino")
    race = _stored(answers, key)
    if _TWISTED_LABEL_RE.search(label):
        return None
    if not label or _OTHER_QUESTION_RE.search(label) or not _applicant_field(field) or not (hispanic if asks_hispanic else race):
        return None
    flag = "1" if asks_hispanic else "0"
    value = hispanic if asks_hispanic else race
    if field.kind == "text":
        if field.options:
            return None
        return Resolution(
            field, key, "fill", value=value, option_rule=RULE,
            option_args=[key, race, hispanic, flag],
            reason="your stored self-identification answer, chosen from the menu",
        )
    picked = pick(key, race, hispanic, flag, field.options)
    if picked is None:
        return None
    return Resolution(
        field, key, "fill", value=picked, reason="your stored self-identification answer"
    )
