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
_ANY_OF_RE = re.compile(r"\bare you any of the following\b(.*)", re.S)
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


def answer(field: FieldSpec, answers: dict[str, str]) -> Resolution | None:
    """The resolution for a citizenship / export-control question, or None when the field is
    none of those or no citizenship is stored (the caller then treats it as it always did)."""
    status = str(answers.get(KEY) or "").strip()
    if status not in _STATUSES or field.kind not in ("select", "radio") or not field.options:
        return None
    text = _plain(f"{field.label} {field.placeholder}")
    if not text or _NEVER_RE.search(text):
        return None

    def fill(value: str | None, why: str) -> Resolution:
        if value is None:
            return Resolution(field, KEY, "ask", reason="citizenship question: no single clear option")
        return Resolution(field, KEY, "fill", value=value, reason=why)

    yes, no = _exact(field.options, "yes"), _exact(field.options, "no")
    if yes and no:
        if _EXPORT_LICENSE_RE.search(text):
            word = derive_export_license_required(status)
            return fill(no if word == "no" else None, "no export license needed for a U.S. person")
        if _US_PERSON_RE.search(text) or _CITIZEN_OR_LPR_RE.search(text):
            word = derive_us_person(status)
            return fill(yes if word == "yes" else None, "a U.S. person: citizen or lawful permanent resident")
        tail = _ANY_OF_RE.search(text)
        if tail and _EXPORT_CUE_RE.search(text):
            word = derive_listed_category(status, tail.group(1))
            return fill(yes if word == "yes" else None, "his status is among the listed categories")
        return None
    if _QUESTION_CUE_RE.search(text) and (
        any(_CITIZEN_RE.search(_plain(o)) for o in field.options)
        and any(_PR_RE.search(_plain(o)) for o in field.options)
    ):
        return fill(derive_status_option(status, field.options), "the option that states his citizenship")
    return None
