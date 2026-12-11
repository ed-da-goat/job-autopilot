"""Optional internship/co-op term filter (summer, fall, spring, winter).

A posting is excluded only when its title, or failing that a clear description sentence, names a
term and every named term is outside the student's chosen set. Anything ambiguous stays in:
no term named, a term word that is not a term ("Spring Boot", "Fall Protection"), or at least
one named term the student chose. Pure functions.
"""

from __future__ import annotations

import re

TERM_CHOICES = ("summer", "fall", "spring", "winter")
_WORD_TERM = {"summer": "summer", "fall": "fall", "autumn": "fall", "spring": "spring", "winter": "winter"}

_SEASON = r"(?:summer|fall|autumn|spring|winter)"
_SEP = r"\s*(?:/|,|&|\+|-|–|—|\band\b|\bor\b)\s*"
_INTERN = r"(?:interns?\b|internships?\b|co-?ops?\b)"
_GROUP = re.compile(rf"(?<![a-z]){_SEASON}(?:{_SEP}{_SEASON})*(?![a-z])", re.I)
_YEAR_AFTER = re.compile(r"^[\s,]*(20\d\d)\b")
_WORD_AFTER = re.compile(rf"^\s*(?:term|semester|session|cohort|program|rotation|quarter|{_INTERN})", re.I)
_END_AFTER = re.compile(r"^\s*(?:[)\]|,;]|$)")
_INTERN_BEFORE = re.compile(rf"{_INTERN}\s*[-–—:(,]*\s*$", re.I)
# A sentence about the role's own term, not about when to apply or what past interns did.
_SENTENCE_CUE = re.compile(
    r"\bterm\b|semester|session|cohort|duration|\bruns?\b|running|available|taking place"
    r"|this (?:is|internship|co-?op|position|role)|seeking|looking for|hiring for|\bstarts?\b|starting"
)
_SENTENCE_SKIP = re.compile(
    r"apply|application|deadline|posted|opens?\b|closes?\b|before|prior|previous|\blast\b|\bpast\b"
    r"|graduat|convert|return offer|full[- ]time|\bfuture\b|also|other|additional|\bmay also\b",
    re.I,
)


def load_terms(value: object) -> tuple[str, ...]:
    """The top-level `terms` key: () when unset (all terms), else a subset of TERM_CHOICES.
    Naming all four is the same as naming none."""
    if value is None:
        return ()
    items = [value] if isinstance(value, str) else value
    if not isinstance(items, list) or not all(isinstance(i, str) for i in items):
        raise ValueError(f"terms must be a list drawn from: {', '.join(TERM_CHOICES)}")
    bad = [i for i in items if i not in TERM_CHOICES]
    if bad:
        raise ValueError(f"terms has unknown value(s) {bad!r}; allowed: {', '.join(TERM_CHOICES)}")
    chosen = tuple(dict.fromkeys(items))
    return () if set(chosen) == set(TERM_CHOICES) else chosen


def _tagged(text: str, m: re.Match) -> bool:
    """"Intern (Fall)", "Co-op - Spring": the season closes a phrase that follows intern/co-op."""
    return bool(_INTERN_BEFORE.search(text[:m.start()]) and _END_AFTER.match(text[m.end():]))


def _named(text: str, *, need_year: bool = False) -> tuple[list[str], str]:
    """(terms named, year or '') for the term mentions in one piece of text. A mention is a
    season group that has a year after it, or the word intern/co-op/term/semester next to it."""
    terms: list[str] = []
    year = ""
    for m in _GROUP.finditer(text):
        after = text[m.end():]
        y = _YEAR_AFTER.match(after)
        if not (y or (not need_year and (_WORD_AFTER.match(after) or _tagged(text, m)))):
            continue
        if y:
            year = y.group(1)
        for word in re.findall(_SEASON, m.group(0), re.I):
            term = _WORD_TERM[word.lower()]
            if term not in terms:
                terms.append(term)
    return terms, year


def _sentences(text: str) -> list[str]:
    return [p.strip() for p in re.split(r"(?<=[.!?])\s+|\n+|•", text) if p.strip()]


def _reason(terms: list[str], year: str, chosen: tuple[str, ...]) -> str:
    named = "/".join(t.capitalize() for t in terms) + (f" {year}" if year else "")
    mine = "/".join(t.capitalize() for t in chosen)
    return f"term: {named} only; you chose {mine}"


def check_posting(title: str, description: str, chosen: tuple[str, ...] | list[str] | None) -> str | None:
    """Plain-words exclude reason, or None when the posting may suit the chosen terms."""
    if not chosen or set(chosen) >= set(TERM_CHOICES):
        return None
    chosen = tuple(chosen)
    terms, year = _named(title or "")
    if not terms:
        year = ""
        for sentence in _sentences(description or ""):
            if _SENTENCE_SKIP.search(sentence) or not _SENTENCE_CUE.search(sentence):
                continue
            if not re.search(_INTERN, sentence, re.I):
                continue
            found, y = _named(sentence, need_year=True)
            for t in found:
                if t not in terms:
                    terms.append(t)
            year = year or y
    if terms and not set(terms) & set(chosen):
        return _reason(terms, year, chosen)
    return None
