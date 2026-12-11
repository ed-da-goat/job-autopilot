"""Conservative graduation-window and degree-level eligibility check.

A posting is excluded only when its own text states a graduation window or year that does not
contain the student's graduation month, or requires a graduate degree the student lacks. Anything
ambiguous stays in. Pure functions; `load_candidate()` reads the student's facts.
"""

from __future__ import annotations

import re
from datetime import date

_MON = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
_MONTH_WORDS = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6, "july": 7,
    "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "jun": 6, "jul": 7, "aug": 8,
    "sep": 9, "sept": 9, "oct": 10, "nov": 11, "dec": 12,
}
# A season covers every month it could plausibly mean, so a window is never narrowed.
_SEASONS = {"fall": (8, 12), "autumn": (8, 12), "winter": (12, 14), "spring": (1, 6), "summer": (5, 8)}

_DATE = re.compile(
    r"\b(?:(?P<h>h[12])\s*(?P<hy>20\d\d)"
    r"|(?P<m>january|february|march|april|may|june|july|august|september|october|november|"
    r"december|jan|feb|mar|apr|jun|jul|aug|sept|sep|oct|nov|dec|fall|autumn|winter|spring|summer)"
    r"\s*,?\s*(?P<my>20\d\d)"
    r"|(?P<y>20\d\d))\b"
)
_GAP = re.compile(r"^\s*(?:,|\b(?:and|or|to|through|thru|until)\b|[-–—/&])(?:\s*(?:,|\b(?:and|or|to|through|thru|until)\b|[-–—/&]))*\s*$")
_GRAD_KW = re.compile(
    r"graduat|class of|ready for full[- ]time employment|expected completion of (?:your |their )?(?:bachelor|undergrad)"
)
_NOT_GRAD_CONTEXT = re.compile(r"\b(?:intern|internship|co-?op|program|start|starting|term|session|cohort|rotation)")
_OPEN_AFTER = re.compile(r"^\s*(?:\)|\])?\s*(?:or|and)\s+(?:later|after|beyond|onward)|^\s*\+|^\s*(?:and|or) (?:thereafter)")
_PREFERRED = re.compile(r"preferred|nice to have|\bplus\b|bonus|ideal")
_UPPER_AFTER = re.compile(r"^\s*(?:\)|\])?\s*(?:or|and)\s+(?:earlier|before|sooner)")
_LOWER_BEFORE = re.compile(r"(?:\bafter|no earlier than|\bsince)\s*[\[(]?\s*$")
_UPPER_BEFORE = re.compile(r"(?:no later than|\bby|\bbefore|prior to|on or before|until)\s*[\[(]?\s*$")


def _ym(year: int, month: int) -> int:
    return year * 12 + month - 1


def _label(ym: int) -> str:
    return f"{_MON[ym % 12].capitalize()} {ym // 12}"


def _token_range(match: re.Match) -> tuple[int, int, bool]:
    """(lo, hi, year_only) in months-since-year-0 for one date token."""
    if match.group("h"):
        year = int(match.group("hy"))
        lo, hi = (1, 6) if match.group("h") == "h1" else (7, 12)
        return _ym(year, lo), _ym(year, hi), False
    if match.group("y"):
        year = int(match.group("y"))
        return _ym(year, 1), _ym(year, 12), True
    year = int(match.group("my"))
    word = match.group("m")
    if word in _SEASONS:
        lo, hi = _SEASONS[word]
        return _ym(year, lo), _ym(year, 1) + hi - 1, False
    month = _MONTH_WORDS[word]
    return _ym(year, month), _ym(year, month), False


def _segments(text: str) -> list[str]:
    text = re.sub(r"\b(jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec)\.", r"\1", text)
    parts = re.split(r"(?<=[.!?])\s+|\n+|•", text)
    return [p.strip() for p in parts if p.strip()]


def graduation_constraints(text: str) -> list[tuple[int | None, int | None, str]]:
    """Every graduation constraint the text states, as (lo, hi, kind). lo/hi are months
    (None = open); kind is 'window', 'year', 'lower' or 'upper'."""
    found: list[tuple[int | None, int | None, str]] = []
    for seg in _segments(text):
        if not _GRAD_KW.search(seg):
            continue
        tokens = list(_DATE.finditer(seg))
        groups: list[list[re.Match]] = []
        for tok in tokens:
            if groups and _GAP.match(seg[groups[-1][-1].end():tok.start()]):
                groups[-1].append(tok)
            else:
                groups.append([tok])
        for group in groups:
            first, last = group[0], group[-1]
            before = seg[:first.start()]
            after = seg[last.end():]
            kw = None
            for kw in _GRAD_KW.finditer(before):
                pass
            kw_before = kw is not None and first.start() - kw.end() <= 70 and not _DATE.search(before[kw.end():])
            kw_after = bool(_GRAD_KW.match(after.lstrip(" ,)]").lstrip()[:20])) and len(after) - len(after.lstrip()) <= 3
            if not (kw_before or kw_after):
                continue
            if _NOT_GRAD_CONTEXT.search(before[-25:]) or _NOT_GRAD_CONTEXT.match(after.lstrip(" )],")[:14]):
                continue
            if _PREFERRED.search(before[-90:]):
                continue  # "preferred: expected 2027 graduate" is a wish, not a requirement
            ranges = [_token_range(t) for t in group]
            lo = min(r[0] for r in ranges)
            hi = max(r[1] for r in ranges)
            if _OPEN_AFTER.match(after):
                found.append((lo, None, "lower"))
            elif _UPPER_AFTER.match(after):
                found.append((None, hi, "upper"))
            elif _LOWER_BEFORE.search(before[-25:]):
                found.append((lo, None, "lower"))
            elif _UPPER_BEFORE.search(before[-25:]):
                found.append((None, hi, "upper"))
            elif len(group) > 1:
                found.append((lo, hi, "window"))
            else:
                year = lo // 12
                found.append((_ym(year, 1), _ym(year, 12), "year"))
    return found


def _describe(lo: int | None, hi: int | None, kind: str) -> str:
    if kind == "lower":
        return f"wants grads {_label(lo)} or later"
    if kind == "upper":
        return f"wants grads by {_label(hi)}"
    if kind == "year":
        return f"wants grads in {lo // 12}"
    if lo // 12 == hi // 12 and lo % 12 == 0 and hi % 12 == 11:
        return f"wants grads in {lo // 12}"
    return f"wants grads {_label(lo)} to {_label(hi)}"


def grad_window_reason(text: str, grad_year: int, grad_month: int) -> str | None:
    """Plain-words exclude reason, or None when the posting may suit this graduation date."""
    student = _ym(grad_year, grad_month)
    constraints = graduation_constraints(text)
    if not constraints:
        return None
    for lo, hi, _kind in constraints:
        if (lo is None or student >= lo) and (hi is None or student <= hi):
            return None  # at least one stated constraint admits the student
    lo, hi, kind = constraints[0]
    return f"grad_window: {_describe(lo, hi, kind)}; you graduate {_label(student)}"


# --- degree level -------------------------------------------------------------------------

_GRAD_DEGREE = re.compile(r"\bmba\b|\bmaster'?s\b|\bmasters\b|\bph\.?\s?d\b|\bdoctoral\b|\bdoctorate\b")
_UNDERGRAD = re.compile(r"\bbachelor|\bundergrad|\bb\.?[sa]\.?(?:/|\b)|\bbs/|\bassociate|\bhigh school|\bcollege|\buniversity|\bany degree|\bjunior|\bsophomore|\bfreshman")
_SOFT = re.compile(r"prefer|\bplus\b|bonus|nice to have|ideal|desired|advantage|a plus|or equivalent|considered|welcome")
_REQ_CONTEXT = re.compile(r"enrolled|pursuing|candidate|applicant|must|require|seeking|currently|student|working toward|completed|holding|possess|with an? ")


def degree_reason(title: str, text: str) -> str | None:
    """Exclude reason when the posting is for MBA / Master's / PhD students only."""
    if _UNDERGRAD.search(title) or _UNDERGRAD.search(text):
        return None
    hit = _GRAD_DEGREE.search(title)
    if hit:
        return f"grad_degree: wants {_degree_name(hit.group(0))} students; you are a bachelor's student"
    for seg in _segments(text):
        hit = _GRAD_DEGREE.search(seg)
        if hit and _REQ_CONTEXT.search(seg) and not _SOFT.search(seg):
            return f"grad_degree: wants {_degree_name(hit.group(0))} students; you are a bachelor's student"
    return None


def _degree_name(word: str) -> str:
    word = word.replace(".", "").replace(" ", "")
    if word == "mba":
        return "MBA"
    if word.startswith("master"):
        return "Master's"
    if word == "phd" or word.startswith("doctor"):
        return "PhD"
    return word


# --- candidate facts -----------------------------------------------------------------------

_BACHELOR = re.compile(r"\bbachelor|\bb\.?\s?[sa]\.?\b|\bbsc\b|\bbeng\b|\bb\.?eng\b", re.I)


def degree_level_of(text: str) -> str:
    """'bachelor' when the text names a bachelor's degree; '' when unknown or graduate."""
    return "bachelor" if _BACHELOR.search(text or "") else ""


def load_candidate(prefs=None) -> dict | None:
    """{'year', 'month', 'degree_level'} for the student, or None when no graduation date is
    known. Reads `graduation = "YYYY-MM"` from [standing_answers]; falls back to the setup
    sidecar (grad_month/grad_year) for people who set up before that key existed."""
    year = month = 0
    level = ""
    sa = getattr(prefs, "standing_answers", None)
    if sa is not None:
        m = re.fullmatch(r"\s*(20\d\d)-(\d\d)\s*", sa.graduation or "")
        if m and 1 <= int(m.group(2)) <= 12:
            year, month = int(m.group(1)), int(m.group(2))
        level = (sa.degree_level or "").strip().lower() or degree_level_of(sa.education_text)
    if not year:
        try:
            from jobhunt import setup_state

            side = setup_state._sidecar()
        except Exception:
            side = {}
        y, mo = side.get("grad_year"), side.get("grad_month")
        if isinstance(y, int) and isinstance(mo, int) and 1 <= mo <= 12 and 2000 <= y <= 2100:
            year, month = y, mo
    if not year:
        return None
    return {"year": year, "month": month, "degree_level": level}


def check_posting(title: str, description: str, candidate: dict | None) -> str | None:
    """Exclude reason for one posting (title and description already lowercased), or None."""
    if not candidate:
        return None
    reason = grad_window_reason(description, candidate["year"], candidate["month"])
    if reason:
        return reason
    if candidate.get("degree_level") == "bachelor":
        return degree_reason(title, description)
    return None


def graduation_value(year: int, month: int) -> str:
    return date(year, month, 1).strftime("%Y-%m")
