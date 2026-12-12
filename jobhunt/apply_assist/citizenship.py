"""Citizenship and export-control questions (defense and space employers).

Setup stores an optional `citizenship` answer ("us_citizen", "permanent_resident" or
"other"). This module answers only the question shapes below, and only when the form's own
wording and options make the answer unambiguous. Anything else is asked about, exactly as
before: security clearance, prior government employment and government-official questions
are never touched here.

  * a list of citizenship categories (Anduril "Citizenship Status", export-controls
    lists, "state which of the following applies to you"): the one option that states the
    candidate's own status, else asked;
  * "Are you a U.S. person under ITAR?" and "Are you a U.S. citizen, lawful permanent
    resident, or protected individual?": Yes for a citizen or a permanent resident;
  * "Are you any of the following ..." under export controls: Yes only when the label
    itself lists a category that is the candidate's status;
  * "Would you require an export license ...?": No for a citizen or a permanent resident.

Pure: no DB, no network.
"""

from __future__ import annotations

import re

from jobhunt.apply_assist.schema import FieldSpec, Resolution

KEY = "citizenship"
_STATUSES = ("us_citizen", "permanent_resident")

_CITIZEN_RE = re.compile(
    r"\b(?:u\.?s\.?a?\.?|united states(?: of america)?|american)\s+(?:citizen|national)"
    r"|\bcitizen of the (?:u\.?s\.?|united states)"
)
_PR_RE = re.compile(r"permanent[ -]resid|lawfully admitted for permanent|green[ -]?card")
# Another category in the same option: the option does not state the candidate's status alone.
_OTHER_RE = re.compile(
    r"refugee|asyl|protected individual|non[- ]?(?:u\.?s\.?|citizen|united)|\bnot\b|\bnone\b"
    r"|neither|temporary|\bvisa\b|\bother\b|foreign"
)
_NEVER_RE = re.compile(
    r"clearance|sponsor|(?:former|current|prior)\s+(?:government|federal)"
    r"|government\s+(?:official|employee)"
)
_QUESTION_CUE_RE = re.compile(
    r"citizenship|citizen|export|itar|u\.?s\.? person|applies to you|immigration|status"
)

_US_PERSON_RE = re.compile(
    r"\bare you (?:currently )?an? [\"']?(?:u\.?s\.?|united states) persons?\b"
)
_CITIZEN_OR_LPR_RE = re.compile(
    r"\bare you an? (?:u\.?s\.?|united states) citizen\b[^?]*permanent[ -]resident"
)
_ANY_OF_RE = re.compile(r"\bare you any of the\b(.*)", re.S)
_EXPORT_CUE_RE = re.compile(r"export control|\bitar\b|\bear\b")
_EXPORT_LICENSE_RE = re.compile(
    r"\b(?:require|need)s? an? export licen[sc]e\b"
)


def _plain(text: str) -> str:
    return " ".join(str(text or "").casefold().replace("’", "'").replace("*", " ").split())


def _exact(options: list[str], word: str) -> str | None:
    hits = [o for o in options if _plain(o).strip(" .") == word]
    return hits[0] if len(hits) == 1 else None


def _status_option(options: list[str], status: str) -> str | None:
    """The one option that states `status` and no other category; None when the list is
    not a list of citizenship categories or has no, or more than one, such option."""
    plain = [_plain(re.sub(r"^\s*\(?\d+[).]\s*", "", o)) for o in options]
    if not any(_CITIZEN_RE.search(p) for p in plain) or not any(_PR_RE.search(p) for p in plain):
        return None
    want = _CITIZEN_RE if status == "us_citizen" else _PR_RE
    hits = [o for o, p in zip(options, plain) if want.search(p) and not _OTHER_RE.search(p)]
    return hits[0] if len(hits) == 1 else None


# One derivation per question type. Each reads the stored `citizenship` value and returns
# the answer word it implies, or None; no answer is a constant of its own.


def derive_us_person(status: str) -> str | None:
    """citizenship in (us_citizen, permanent_resident) -> "yes" ("Are you a U.S. person
    under ITAR / a citizen, LPR or protected individual?"): both statuses are U.S. persons."""
    return "yes" if status in _STATUSES else None


_YES_PERSON_RE = re.compile(r"yes(?: i am| i'm)? an? (?:us|united states) persons?")
_YES_CITIZEN_RE = re.compile(r"yes(?: i am| i'm)? an? (?:us|united states) citizen")
_YES_PR_RE = re.compile(
    r"yes(?: i am| i'm)? an? (?:lawful )?(?:permanent resident|green card holder)"
)


def derive_us_person_option(status: str, options: list[str]) -> str | None:
    """citizenship in (us_citizen, permanent_resident) -> the one option of a U.S.-person
    question that affirms it, when the menu has no bare Yes: either a category list (the one
    option stating the stored status; a protected-individual or visa option is never it), or
    a Yes/No pair worded "Yes, I am a U.S. Person" / "No, ..." (exactly one option opens with
    Yes, every other opens with No, none names another category). None when it is unclear."""
    if status not in _STATUSES:
        return None
    by_status = _status_option(options, status)
    if by_status is not None:
        return by_status
    plain = [_plain(o) for o in options]
    yes = [o for o, p in zip(options, plain) if re.match(r"yes\b", p)]
    if len(yes) != 1 or len(options) < 2 or _OTHER_RE.search(_plain(yes[0])):
        return None
    # The Yes states a U.S. person, or exactly the stored status, and nothing more.
    words = re.sub(r"[^a-z' ]+", " ", _plain(yes[0]).replace(".", "")).split()
    said = " ".join(words)
    want = _YES_CITIZEN_RE if status == "us_citizen" else _YES_PR_RE
    if not (_YES_PERSON_RE.fullmatch(said) or want.fullmatch(said)):
        return None
    if not all(re.match(r"(?:yes|no)\b", p) for p in plain):
        return None
    return yes[0]


def derive_export_license_required(status: str) -> str | None:
    """citizenship in (us_citizen, permanent_resident) -> "no" ("Would you require an export
    license ...?"): a U.S. person needs none."""
    return "no" if status in _STATUSES else None


def derive_listed_category(status: str, listed: str) -> str | None:
    """citizenship -> "yes" for "Are you any of the following ...", only when the label's own
    list names the stored status (us_citizen: a citizen category; permanent_resident: a
    permanent-resident category)."""
    want = {"us_citizen": _CITIZEN_RE, "permanent_resident": _PR_RE}.get(status)
    return "yes" if want is not None and want.search(listed) else None


def derive_status_option(status: str, options: list[str]) -> str | None:
    """citizenship -> the one option of a category list that states that status (us_citizen:
    the U.S. citizen / national option; permanent_resident: the lawful permanent resident
    option); None unless the list has exactly one such option."""
    return _status_option(options, status) if status in _STATUSES else None


# Wording that changes what a Yes or an option means: a negation, an instruction under the
# question, dual citizenship (setup cannot record it) or a second question joined on.
_TWISTED_RE = re.compile(
    r"\bnot\b|\bnon[- ]|\bother than\b|\bonly\b|\bnote\b|\bdual\b|\balso\b|"
    r"\b(?:select|answer) (?:yes|no)\b|\band (?:are|have|do|did|will|can|willing)\b"
)

_FOLLOWUP_RE = re.compile(r"^if\b|explain|specify|describe|\bcountry\b")
_STATUS_LIST_CUE_RE = re.compile(
    r"citizenship status|citizenship|export control|which of the following applies"
    r"|immigration status|work status"
)
STATUS_LIST, US_PERSON, EXPORT_LICENSE, LISTED = "status_list", "us_person", "export_license", "listed"
RULE = "citizenship"  # solve.pick_option rule; args = [question type, status, listed text]


def _question_type(text: str) -> tuple[str, str] | None:
    """(question type, text after "any of the following") for a label, or None."""
    if _EXPORT_LICENSE_RE.search(text):
        return EXPORT_LICENSE, ""
    if _US_PERSON_RE.search(text) or _CITIZEN_OR_LPR_RE.search(text):
        return US_PERSON, ""
    tail = _ANY_OF_RE.search(text)
    if tail and _EXPORT_CUE_RE.search(text):
        return LISTED, tail.group(1)
    if _FOLLOWUP_RE.search(text) or not _STATUS_LIST_CUE_RE.search(text):
        return None
    return STATUS_LIST, ""


def _word_option(options: list[str], word: str | None) -> str | None:
    return _exact(options, word) if word else None


def pick(qtype: str, status: str, listed: str, options: list[str]) -> str | None:
    """The option of a menu that the stored `citizenship` implies for this question type.
    Derivations (key citizenship -> rule):
      status_list    -> derive_status_option: the option stating that status
      us_person      -> derive_us_person: Yes, else derive_us_person_option
      export_license -> derive_export_license_required: No
      listed         -> derive_listed_category: Yes when the label's own list names the status
    None when the options do not make exactly one such pick."""
    if qtype == STATUS_LIST:
        return derive_status_option(status, options)
    if qtype == US_PERSON:
        return _word_option(options, derive_us_person(status)) or derive_us_person_option(
            status, options
        )
    if qtype == EXPORT_LICENSE:
        return _word_option(options, derive_export_license_required(status))
    if qtype == LISTED:
        return _word_option(options, derive_listed_category(status, listed))
    return None


def answer(field: FieldSpec, answers: dict[str, str]) -> Resolution | None:
    """The resolution for a citizenship / export-control question, or None when the field is
    none of those or no usable citizenship is stored (the caller then treats it as it
    always did). A react-select (kind text, options unseen) gets the rule `citizenship`,
    applied to its open menu by fill.py."""
    status = str(answers.get(KEY) or "").strip()
    if status not in _STATUSES or field.kind not in ("select", "radio", "text"):
        return None
    text = _plain(f"{field.label} {field.placeholder}")
    if not text or _NEVER_RE.search(text) or _TWISTED_RE.search(text):
        return None
    found = _question_type(text)
    if found is None:
        return None
    qtype, listed = found
    ask = Resolution(field, KEY, "ask", reason="citizenship question: no single clear option")
    if field.options:
        if field.kind == "text":
            return None
        picked = pick(qtype, status, listed, field.options)
        if picked is None:
            return ask
        return Resolution(field, KEY, "fill", value=picked, reason=f"{qtype} from stored citizenship")
    if field.kind != "text":
        return None
    if qtype == LISTED and derive_listed_category(status, listed) is None:
        return ask
    word = {
        US_PERSON: derive_us_person(status),
        EXPORT_LICENSE: derive_export_license_required(status),
        LISTED: derive_listed_category(status, listed),
        STATUS_LIST: status,
    }[qtype]
    if word is None:
        return ask
    return Resolution(
        field, KEY, "fill", value=word.capitalize() if qtype != STATUS_LIST else word,
        option_rule=RULE, option_args=[qtype, status, listed],
        reason=f"{qtype} from stored citizenship, chosen from the menu",
    )


# Click mode ([autoapply] answer_citizenship): only the two plain question shapes, only for a
# stored us_citizen, and never a question about other countries, another person or a clearance.
_CLICK_HOLD_RE = re.compile(
    r"\bdual\b|\banother\b|\bother (?:countr|nation)|\bany (?:other )?countr|\bcountries\b"
    r"|\bspouse\b|\bfamily\b|\brelative|\bparent|\bhousehold\b|\banyone\b|\bsomeone\b"
    r"|\bhave you ever\b|\bpreviously\b|\bsecret\b|\bpolygraph\b"
)


def click_may_answer(field: FieldSpec, answers: dict[str, str]) -> bool:
    """Whether click mode may send this field's citizenship answer: the stored status is
    us_citizen and the label is a citizenship-status menu or a U.S.-person / citizen-LPR
    question (not export-license or "any of the following" shapes, not the held wordings)."""
    if str(answers.get(KEY) or "").strip() != "us_citizen":
        return False
    text = _plain(f"{field.label} {field.placeholder}")
    if not text or _CLICK_HOLD_RE.search(text):
        return False
    found = _question_type(text)
    return found is not None and found[0] in (STATUS_LIST, US_PERSON)
