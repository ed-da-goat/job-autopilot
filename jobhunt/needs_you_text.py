"""Plain-English to-do lines for a needs-you item.

The engine's reasons are for debugging ("required field needs a human: Q (no stored
answer for 'onsite_ok')"). They stay in the ledger, but the Autopilot view shows these
short lines instead: one per distinct thing the student has to do, no key names, no
trailing asterisks, no repeats. Every reason the engine writes (autoapply.py,
apply_assist/submit.py) is mapped here by its prefix; anything else falls back to
FALLBACK."""

from __future__ import annotations

import re

from jobhunt.apply_assist import questions as qa

FALLBACK = "Open the posting and finish it by hand"
_SOLVE = "Solve the CAPTCHA on the form"
_CHECK = "Check the thank-you page: we clicked Send but saw no confirmation"
_HANDOFF = "Check whether you sent it: the form was handed to you and no confirmation was seen"
_HUMAN = "Finish the human check on the form (CAPTCHA or emailed code), then send it"
_APPLIED = "Check whether you already applied, and mark it in the app if you did"
_RESUME = "Attach your resume on the form"

_TAILS = {"answer it yourself", "never clicked a second time"}
_TRAILING_REASON = re.compile(r"\s*\((?:no stored answer for [^)]*|unrecognized field|[^()]*)\)\s*$")
_QUOTED = re.compile(r'"([^"]+)"')

# Prefixes whose rest-of-line is a form question: (prefix, strip a trailing "(reason)")
_QUESTION_PREFIXES = (
    ("required field needs a human:", True),
    ("required field was skipped:", True),
    ("required field failed to fill:", True),
    ("required field did not stick after filling:", False),
    ("required question is unanswered:", False),
    ("required question the gate cannot read:", False),
    ("ai-drafted answer is never auto-submitted:", False),
)
# (prefix, line); the first prefix a part starts with wins
_FIXED = (
    ("bot challenge:", _SOLVE),
    ("human check after the click", _HUMAN),
    ("submit clicked, but a human check", _HUMAN),
    ("sign-in wall", "Sign in on the company site"),
    ("sign-in / create-account wall", "Sign in on the company site"),
    ("page already shows a submission confirmation", _APPLIED),
    ("already attempted:", _APPLIED),
    ("already submitted:", _APPLIED),
    ("resume upload", _RESUME),
    ("no resume upload was recorded", _RESUME),
    ("tailored resume pdf is missing", _RESUME),
    ("cover letter upload failed", "Attach your cover letter on the form"),
    ("the ats flagged the submission as possible spam", "The site flagged it as possible spam: apply by hand"),
    ("the application was submitted but the db record", "Mark it as applied in the app: the site took it"),
    ("no confirmation page seen within", _HANDOFF),
    ("page closed before any confirmation", _HANDOFF),
    ("handed to you; no confirmation", _HANDOFF),
    ("no confirmation page within", _CHECK),
    ("no confirmation seen", _CHECK),
    ("ats ", "This job site is not supported yet: apply by hand"),
)


def _clean(label: str) -> str:
    return qa.clean_label(label)


def _question_line(label: str) -> str:
    label = _clean(label)
    if not label:
        return FALLBACK
    if qa._CONSENT.search(label):
        return f"Agree or decline on the form: {label}"
    if qa.is_company_dependent(label):
        return f"Answer on the form: {label}"
    return f"Answer: {label}"


def _line(part: str) -> str:
    low = part.lower()
    for prefix, strip in _QUESTION_PREFIXES:
        if low.startswith(prefix):
            rest = part[len(prefix):].strip()
            return _question_line(_TRAILING_REASON.sub("", rest) if strip else rest)
    if low.startswith("honesty gate"):
        found = _QUOTED.search(part)
        return _question_line(found.group(1)) if found else FALLBACK
    if low.startswith("required checkbox is unchecked"):
        _, _, label = part.partition("): ")
        label = _clean(label)
        return f"Agree or decline on the form: {label}" if label else FALLBACK
    for prefix, text in _FIXED:
        if low.startswith(prefix):
            return text
    return FALLBACK


def plain_items(item: dict) -> list[str]:
    """The distinct things this needs-you item is waiting on, as short plain lines."""
    parts = [str(b) for b in (item.get("blockers") or []) if str(b).strip()]
    if not parts:
        # The reason joins blockers with "; ", which cuts the tail of two blockers that
        # contain "; " themselves loose: drop those fragments.
        parts = [p for p in str(item.get("reason") or "").split("; ")
                 if p.strip() and p.strip().lower() not in _TAILS]
    out: list[str] = []
    for part in parts:
        line = _line(part.strip())
        if line not in out:
            out.append(line)
    return out or [FALLBACK]
