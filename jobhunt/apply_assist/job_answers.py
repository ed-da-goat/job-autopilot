"""Answers the student gives for ONE posting (table job_answers).

A question about the company or the posting ("Have you previously interviewed at X?", "What is
your top location preference?") has no answer that fits every form. The student answers it for
one posting; the answer is keyed by (posting id, normalised label) and the lane lays it over that
posting's answers only (as "job:<id>:<label>", see questions.job_key). Nothing reads it for any
other posting, and nothing here fills or submits.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from typing import Any

from jobhunt.apply_assist import questions as qa

_CHOICE_KINDS = ("select", "radio")
_MAX_MULTI_CHARS = 2000
MAX_ESSAY_CHARS = 6000  # an essay box with no limit of its own takes up to this much


def encode_multi(picked: list[str]) -> str:
    """The stored text of a multi-select answer: a JSON array of the option texts, each with
    spacing normalised, in the order given. The one place the encoding lives."""
    return json.dumps([" ".join(str(o).split()) for o in picked], ensure_ascii=False)


def decode_multi(text: Any) -> list[str] | None:
    """The option texts in a stored multi-select answer, or None when `text` is not one (not
    a JSON array of non-empty strings, or an empty array)."""
    if not isinstance(text, str) or not text.lstrip().startswith("["):
        return None
    try:
        listed = json.loads(text)
    except ValueError:
        return None
    if not isinstance(listed, list) or not listed or not all(isinstance(o, str) for o in listed):
        return None
    picked = [" ".join(o.split()) for o in listed]
    return picked if all(picked) else None


def get_for_posting(conn: sqlite3.Connection, posting_id: int) -> dict[str, str]:
    """{job:<posting id>:<label key>: value} for this posting alone."""
    if conn is None:
        return {}
    rows = conn.execute(
        "SELECT label_key, value FROM job_answers WHERE posting_id = ?", (int(posting_id),)
    ).fetchall()
    return {f"{qa.JOB_PREFIX}{int(posting_id)}:{r['label_key']}": r["value"] for r in rows}


def answered_labels(conn: sqlite3.Connection, posting_id: int) -> set[str]:
    return {
        r["label_key"]
        for r in conn.execute("SELECT label_key FROM job_answers WHERE posting_id = ?", (int(posting_id),))
    }


def get_options_for_posting(conn: sqlite3.Connection, posting_id: int) -> dict[str, list[str]]:
    """{job:<posting id>:<label key>: the option texts the form showed when the student
    answered} for this posting alone. An answer with none captured maps to []."""
    if conn is None:
        return {}
    rows = conn.execute(
        "SELECT label_key, options FROM job_answer_options WHERE posting_id = ?", (int(posting_id),)
    ).fetchall()
    out: dict[str, list[str]] = {}
    for r in rows:
        try:
            listed = json.loads(r["options"] or "[]")
        except ValueError:
            listed = []
        out[f"{qa.JOB_PREFIX}{int(posting_id)}:{r['label_key']}"] = [str(o) for o in listed] if isinstance(listed, list) else []
    return out


def set_answer(conn: sqlite3.Connection, posting_id: int, label: str, value: str,
               options: list[str] | None = None) -> None:
    """Store the answer, with the option texts the blocker showed (empty when none were)."""
    now = datetime.now(UTC).isoformat()
    key = qa.norm_label(label)
    conn.execute(
        """INSERT INTO job_answers (posting_id, label_key, label, value, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?)
           ON CONFLICT(posting_id, label_key) DO UPDATE SET
               value=excluded.value, label=excluded.label, updated_at=excluded.updated_at""",
        (int(posting_id), key, qa.clean_label(label), value, now, now),
    )
    shown = [" ".join(str(o).split()) for o in (options or []) if str(o).strip()][: qa._MAX_OPTIONS]
    conn.execute(
        """INSERT INTO job_answer_options (posting_id, label_key, options) VALUES (?, ?, ?)
           ON CONFLICT(posting_id, label_key) DO UPDATE SET options=excluded.options""",
        (int(posting_id), key, json.dumps(shown)),
    )
    conn.commit()


def check_value(question: dict, value: Any) -> str:
    """The value to store, or ValueError with a plain sentence. A list question takes only the
    form's own option text, as the form spells it; a yes/no question without a recorded list
    takes Yes or No. Nothing that agrees to something is stored."""
    if question.get("multi"):
        return _check_multi(question, value)
    if question.get("kind") == "essay":
        return check_essay(question, value)
    if not isinstance(value, str):
        raise ValueError("Type an answer first.")
    text = " ".join(value.split())
    if not text:
        raise ValueError("Type an answer first.")
    if len(text) > 300:
        raise ValueError("That answer is too long. Keep it to a short line.")
    options = [o for o in question.get("options") or [] if isinstance(o, str)]
    if options:
        match = [o for o in options if " ".join(o.split()) == text]
        if len(match) != 1:
            raise ValueError("Choose one of the options the form offers.")
        text = " ".join(match[0].split())
    elif question.get("kind") == "yesno":
        word = text.casefold().rstrip(".")
        if word not in ("yes", "no"):
            raise ValueError("Answer Yes or No.")
        text = "Yes" if word == "yes" else "No"
    from jobhunt.apply_assist import provenance

    if qa.is_consent_option(text) or provenance.picked_assents(text) or provenance.assents(text):
        raise ValueError("Answer this one on the form yourself: it agrees to or certifies something.")
    return text


def check_essay(question: dict, value: Any) -> str:
    """The student's essay as typed: paragraphs kept (only line endings and the ends are
    tidied), never cut. Longer than the box allows is refused with the numbers, so the student
    shortens it. A consent question never reaches here (questions.job_refusal)."""
    if not isinstance(value, str):
        raise ValueError("Type an answer first.")
    text = value.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        raise ValueError("Type an answer first.")
    limit = question.get("max") if isinstance(question.get("max"), int) and question.get("max") > 0 else 0
    if qa.utf16_len(text) > (limit or MAX_ESSAY_CHARS):
        raise ValueError(
            f"That answer is {qa.utf16_len(text)} characters and this box takes {limit or MAX_ESSAY_CHARS}. "
            "Shorten it; nothing is cut for you."
        )
    return text


def _check_multi(question: dict, value: Any) -> str:
    """A multi-select takes a list of the form's own option texts (or its encoding), each
    exactly once. Nothing that agrees to something is stored."""
    picked = decode_multi(value) if isinstance(value, str) else None
    if isinstance(value, list):
        picked = [" ".join(str(o).split()) for o in value] or None
    if picked is None or not all(picked):
        raise ValueError("Choose at least one option.")
    options = {" ".join(o.split()): o for o in question.get("options") or [] if isinstance(o, str)}
    if not options:
        raise ValueError("Choose from the options the form offers.")
    if len(set(p.casefold() for p in picked)) != len(picked) or any(p not in options for p in picked):
        raise ValueError("Choose each option the form offers at most once.")
    from jobhunt.apply_assist import provenance

    if any(qa.is_consent_option(p) or provenance.picked_assents(p) or provenance.assents(p) for p in picked):
        raise ValueError("Answer this one on the form yourself: it agrees to or certifies something.")
    text = encode_multi(picked)
    if len(text) > _MAX_MULTI_CHARS:
        raise ValueError("That is too many options.")
    return text


def _key_of(spec: Any) -> str:
    """The normalised key of a field's question: its label, with its context when the same
    label appears twice on the form (a duplicate with no context has no key)."""
    if getattr(spec, "dup_label", False) and not getattr(spec, "context", ""):
        return ""
    return qa.norm_label(qa.job_label(getattr(spec, "label", "") or "", getattr(spec, "context", "") or ""))


def multi_of(digest: Any) -> list[str]:
    """The normalised labels of the multi-select questions a run left unanswered."""
    out = []
    for res in getattr(digest, "residual", None) or []:
        spec = getattr(res, "field", None)
        key = _key_of(spec) if spec is not None else ""
        if key and getattr(spec, "multi", False) and getattr(spec, "menu_options", None):
            out.append(key)
    return out


def _chain_of(spec: Any) -> list[str]:
    chain = [" ".join(str(h).split()) for h in (getattr(spec, "sections", None) or [])]
    chain = [h for h in chain if h]
    own = " ".join(str(getattr(spec, "section", "") or "").split())
    return chain or ([own] if own else [])


def sections_of(digest: Any) -> dict[str, str]:
    """{normalised label: the heading to show above it} for the questions a run left
    unanswered: the outermost heading that is not the label, then the inner one if different."""
    out: dict[str, str] = {}
    for res in getattr(digest, "residual", None) or []:
        spec = getattr(res, "field", None)
        key = _key_of(spec) if spec is not None else ""
        chain = _chain_of(spec) if spec is not None else []
        if key and chain:
            inner, outer = chain[0], chain[-1]
            out[key] = (outer if outer == inner else f"{outer} > {inner}")[:200]
    return out


def section_chains_of(digest: Any) -> dict[str, list[str]]:
    """{normalised label: every heading around it, innermost first}, for the other-person check."""
    out: dict[str, list[str]] = {}
    for res in getattr(digest, "residual", None) or []:
        spec = getattr(res, "field", None)
        key = _key_of(spec) if spec is not None else ""
        chain = _chain_of(spec) if spec is not None else []
        if key and chain:
            out[key] = chain
    return out


def menus_of(digest: Any) -> list[str]:
    """The normalised labels of the react-select menus (single or multi) whose options a run
    read: the questions the student picks an exact option for."""
    out = []
    for res in getattr(digest, "residual", None) or []:
        spec = getattr(res, "field", None)
        key = _key_of(spec) if spec is not None else ""
        if key and getattr(spec, "menu_options", None):
            out.append(key)
    return out


def options_of(digest: Any) -> dict[str, list[str]]:
    """{normalised label: the form's option texts} for the list questions a run left unanswered."""
    out: dict[str, list[str]] = {}
    for res in getattr(digest, "residual", None) or []:
        spec = getattr(res, "field", None)
        if spec is None:
            continue
        menu = list(getattr(spec, "menu_options", None) or [])
        if getattr(spec, "kind", "") not in _CHOICE_KINDS and not menu:
            continue
        opts = [" ".join(str(o).split()) for o in (menu or spec.options or []) if str(o).strip()]
        key = _key_of(spec)
        if key and opts:
            out[key] = opts[: qa._MAX_OPTIONS]
    return out


def essays_of(digest: Any) -> dict[str, int]:
    """{normalised label: the box's character limit, 0 for none} for the long-text boxes (textarea)
    a run left unanswered: the questions the student may answer in his own words for this posting."""
    out: dict[str, int] = {}
    for res in getattr(digest, "residual", None) or []:
        spec = getattr(res, "field", None)
        if spec is None or getattr(spec, "kind", "") != "textarea":
            continue
        key = _key_of(spec)
        if key:
            limit = getattr(spec, "maxlength", 0)
            out[key] = limit if isinstance(limit, int) and limit > 0 else 0
    return out
