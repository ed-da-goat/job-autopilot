"""The student's answer bank: reusable essay answers, each a short title and his own text.

Nothing here fills or sends a form, and the fill, solve and gate code never imports this module.
The Needs-you page only pre-fills a box from a saved answer; the student then saves the text for
one posting (autopilot_state.answer_for_job writes a normal per-job row). The one check made here
is a warning: a saved text that names a company other than the posting's own.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import UTC, datetime

from jobhunt.apply_assist.job_answers import MAX_ESSAY_CHARS

MAX_TITLE_CHARS = 80
_MIN_NAME = 3  # a shorter company name ("3M", "X") is too likely to be part of another word


def _tidy(text: str) -> str:
    return str(text).replace("\r\n", "\n").replace("\r", "\n").strip()


def _check(title: object, text: object) -> tuple[str, str]:
    if not isinstance(title, str) or not isinstance(text, str):
        raise ValueError("Give the answer a title and some text.")
    title = " ".join(title.split())
    text = _tidy(text)
    if not title or not text:
        raise ValueError("Give the answer a title and some text.")
    if len(title) > MAX_TITLE_CHARS:
        raise ValueError(f"Keep the title to {MAX_TITLE_CHARS} characters.")
    if len(text) > MAX_ESSAY_CHARS:
        raise ValueError(f"That answer is {len(text)} characters. The bank holds up to {MAX_ESSAY_CHARS}.")
    return title, text


def list_answers(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute("SELECT id, title, text FROM answer_bank ORDER BY title COLLATE NOCASE").fetchall()
    return [{"id": r["id"], "title": r["title"], "text": r["text"]} for r in rows]


def add(conn: sqlite3.Connection, title: object, text: object) -> int:
    title, text = _check(title, text)
    now = datetime.now(UTC).isoformat()
    try:
        cur = conn.execute(
            "INSERT INTO answer_bank (title, text, created_at, updated_at) VALUES (?, ?, ?, ?)",
            (title, text, now, now),
        )
    except sqlite3.IntegrityError as exc:
        raise ValueError("You already have a saved answer with that title.") from exc
    conn.commit()
    return int(cur.lastrowid)


def update(conn: sqlite3.Connection, answer_id: object, title: object, text: object) -> None:
    title, text = _check(title, text)
    if isinstance(answer_id, bool) or not isinstance(answer_id, int):
        raise ValueError("Choose a saved answer.")
    try:
        cur = conn.execute(
            "UPDATE answer_bank SET title = ?, text = ?, updated_at = ? WHERE id = ?",
            (title, text, datetime.now(UTC).isoformat(), answer_id),
        )
    except sqlite3.IntegrityError as exc:
        raise ValueError("You already have a saved answer with that title.") from exc
    if cur.rowcount == 0:
        raise ValueError("That saved answer is gone.")
    conn.commit()


def delete(conn: sqlite3.Connection, answer_id: object) -> None:
    if isinstance(answer_id, bool) or not isinstance(answer_id, int):
        raise ValueError("Choose a saved answer.")
    conn.execute("DELETE FROM answer_bank WHERE id = ?", (answer_id,))
    conn.commit()


def _plain(name: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", str(name).casefold()).split())


def known_companies(conn: sqlite3.Connection) -> list[str]:
    """Every company on the student's postings (duplicates folded away), as the postings spell it."""
    rows = conn.execute(
        "SELECT DISTINCT company FROM postings WHERE company IS NOT NULL AND TRIM(company) != '' "
        "AND status != 'duplicate'"
    ).fetchall()
    return sorted({" ".join(r["company"].split()) for r in rows})


_SUFFIXES = frozenset({"inc", "llc", "corp", "corporation", "co", "ltd", "platforms", "technologies"})


def _aliases(name: str) -> set[str]:
    """The ways a text may name a company: its plain name, the name with trailing legal and
    filler words dropped ("Stripe, Inc." -> "stripe", "Meta Platforms" -> "meta"), and its first
    word ("Goldman Sachs" -> "goldman"). Too-short ones are left out."""
    words = _plain(name).split()
    while len(words) > 1 and words[-1] in _SUFFIXES:
        words.pop()
    out = {" ".join(words), words[0] if words else "", _plain(name)}
    return {a for a in out if len(a) >= _MIN_NAME}


def other_companies(text: str, own_company: str, companies: list[str]) -> list[str]:
    """The companies in `companies`, other than `own_company`, whose name appears in `text` as
    whole words (case and punctuation aside), by any alias (`_aliases`). A name that contains or
    is contained in the posting's own company name is the same company here ("Acme" and
    "Acme Labs"). A warning only."""
    body = f" {_plain(text)} "
    own_all = _aliases(own_company) | ({_plain(own_company)} if _plain(own_company) else set())
    found = []
    for name in companies:
        mine = _aliases(name)
        if not mine:
            continue
        if any(m == o or m in o or o in m for m in mine for o in own_all):
            continue
        if any(f" {m} " in body for m in mine):
            found.append(name)
    return found


def mentions(conn: sqlite3.Connection, text: str) -> list[str]:
    """Every known company the text names (for the page's immediate warning on a pick)."""
    return other_companies(text, "", known_companies(conn))
