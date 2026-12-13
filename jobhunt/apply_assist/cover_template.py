"""The student's own cover-letter template, rendered to a one-page PDF for click mode.

Honesty rule: the tool never sends a claim the student did not write, and this module uses
no AI. The letter is text the student typed in Setup. Exactly two placeholders may appear,
`{{company}}` and `{{role}}`; each is replaced by the posting's company name and job title
as stored in the postings table, and nothing else about the text changes. The student's
name from the profile is put at the top of the page.

The PDF is written here, in plain Python (one built-in Courier font, so line wrapping is
exact without a width table). It is deterministic: the same text gives the same bytes, so
the click gate can render again and compare, as it does for the resume.

A letter that cannot be rendered honestly parks the form, it is never cut or patched:
a placeholder other than the two, a character the PDF font cannot hold, a word longer than
a line, or more lines than one page holds.

Only a FILE field whose label asks for a cover letter (or a letter of interest or
motivation) takes it. A label that also names a resume, transcript, portfolio or writing
sample is not a cover-letter field. See `is_cover_field`.
"""

from __future__ import annotations

import re
import sqlite3
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from jobhunt import paths
from jobhunt.apply_assist.schema import FieldSpec, Resolution

SOURCE = "cover_letter_template"
PLACEHOLDERS = ("company", "role")
MAX_TEMPLATE_CHARS = 6000

_TOKEN_RE = re.compile(r"\{\{(company|role)\}\}")
_ANY_BRACES_RE = re.compile(r"\{\{|\}\}")

# Page layout: US Letter, 1 inch margins, 11 pt Courier (every glyph is 600/1000 em wide).
_PAGE_W, _PAGE_H, _MARGIN = 612, 792, 72
_FONT_SIZE, _LEADING = 11, 14
_CHAR_W = _FONT_SIZE * 0.6
MAX_COLS = int((_PAGE_W - 2 * _MARGIN) / _CHAR_W)  # 70
MAX_LINES = int((_PAGE_H - 2 * _MARGIN) / _LEADING)  # 46

_COVER_LABEL_RE = re.compile(
    r"\bcover[\s_-]*letter\b|\bletter\s+of\s+(?:interest|motivation)\b|\bmotivation(?:al)?\s+letter\b",
    re.IGNORECASE,
)
# A label that also asks for another document is not a cover-letter field.
_OTHER_FILE_RE = re.compile(
    r"\bresume\b|\bcv\b|transcript|portfolio|writing\s+sample|work\s+sample|\bsample\b"
    r"|reference|certificate|\bcode\b|\bdiploma\b|\bstatement\b|\bpurpose\b|recommendation"
    r"|\bgrades?\b|\bacademic\b|headshot|\bphoto",
    re.IGNORECASE,
)
# The only labels that say nothing about which document: then the input's name or id may decide.
_GENERIC_LABELS = frozenset({"", "attach", "upload", "file", "attachment"})


def _plain_text(value: object) -> str:
    """Lower-case, accents and dots taken off ("Résumé" -> "resume", "C.V." -> "cv"), other
    punctuation and underscores turned to spaces, spacing collapsed."""
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(c for c in text if not unicodedata.combining(c)).casefold().replace(".", "")
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


class CoverLetterError(Exception):
    """The letter cannot be rendered as written. The message is the reason the form parks."""


@dataclass(frozen=True)
class Config:
    template: str = ""
    attach: bool = False


@dataclass(frozen=True)
class Context:
    """What one posting contributes: its stored company and title, and the student's name."""

    company: str
    role: str
    name: str
    posting_id: int


# --- the template ---------------------------------------------------------------------------


def template_errors(text: str) -> str:
    """"" when `text` may be stored; else why not. Only {{company}} and {{role}} are allowed,
    spelled exactly; any other {{...}} (or a stray brace pair) is refused."""
    if len(text) > MAX_TEMPLATE_CHARS:
        return f"This is too long (up to {MAX_TEMPLATE_CHARS} characters)."
    if _ANY_BRACES_RE.search(_TOKEN_RE.sub("", text)):
        return "Only {{company}} and {{role}} can be used between double braces."
    return ""


def _one_line(text: object) -> str:
    """A company or title on one line: control characters (line breaks included) and runs of
    whitespace become single spaces, so the posting's text cannot add lines to the letter."""
    return " ".join("".join(" " if (unicodedata.category(c).startswith("C") or c.isspace()) else c
                            for c in str(text or "")).split())


def substitute(template: str, company: str, role: str) -> str:
    """Fill the two placeholders in a single pass; nothing else changes. A value that itself
    looks like a placeholder is not expanded again."""
    values = {"company": _one_line(company), "role": _one_line(role)}
    return _TOKEN_RE.sub(lambda m: values[m.group(1)], template)


def read_config() -> Config:
    from jobhunt import setup_state

    side = setup_state._sidecar().get("cover_letter")
    if not isinstance(side, dict):
        return Config()
    template = side.get("template")
    return Config(template if isinstance(template, str) else "", side.get("attach") is True)


# --- the field ------------------------------------------------------------------------------


def is_cover_field(field: FieldSpec) -> bool:
    """Whether `field` is a file input asking for a cover letter and nothing else. The visible
    label decides. The input's name and id count only when the label is generic (empty, "Attach",
    "Upload", "File" or "Attachment": some forms label every file input "Attach" and name it
    `cover_letter`). Any other document named in the deciding text refuses it, so a combined
    "Resume / Cover Letter" is parked."""
    if field.kind != "file":
        return False
    label = _plain_text(field.label)
    label_words = " ".join(w for w in label.split() if w not in ("required", "optional"))
    if label_words in _GENERIC_LABELS:
        texts = [_plain_text(field.name), _plain_text(field.elem_id)]
    else:
        texts = [label]
    return any(_COVER_LABEL_RE.search(t) for t in texts) and not any(_OTHER_FILE_RE.search(t) for t in texts)


# --- the PDF --------------------------------------------------------------------------------


def _wrap(text: str) -> list[str]:
    lines: list[str] = []
    for paragraph in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        paragraph = paragraph.expandtabs(4).rstrip()
        if not paragraph:
            lines.append("")
            continue
        current = ""
        for word in paragraph.split(" "):
            if len(word) > MAX_COLS:
                raise CoverLetterError("a word in the letter is longer than one line of the page")
            if not current:
                current = word
            elif len(current) + 1 + len(word) <= MAX_COLS:
                current += " " + word
            else:
                lines.append(current)
                current = word
        lines.append(current)
    return lines


def _escape(line: str) -> bytes:
    try:
        raw = line.encode("cp1252")
    except UnicodeEncodeError as exc:
        raise CoverLetterError("the letter has a character the PDF page cannot hold") from exc
    return raw.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


def layout(text: str, name: str) -> list[str]:
    """The page's lines: the name, a blank line, then the letter. Raises when it is more than
    one page."""
    lines = _wrap(f"{name}\n\n{text.strip()}")
    while lines and not lines[-1]:
        lines.pop()
    if len(lines) > MAX_LINES:
        raise CoverLetterError(
            f"the letter is {len(lines)} lines and one page holds {MAX_LINES}; shorten it"
        )
    return lines


def pdf_bytes(lines: Sequence[str]) -> bytes:
    """A one-page PDF of `lines` in Courier. No dates or ids, so the bytes are repeatable."""
    top = _PAGE_H - _MARGIN - _FONT_SIZE
    stream = bytearray(f"BT /F1 {_FONT_SIZE} Tf {_LEADING} TL {_MARGIN} {top} Td\n".encode())
    for line in lines:
        stream += b"(" + _escape(line) + b") Tj T*\n"
    stream += b"ET"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {_PAGE_W} {_PAGE_H}] "
        "/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>".encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier /Encoding /WinAnsiEncoding >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + bytes(stream) + b"\nendstream",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def render(template: str, ctx: Context) -> bytes:
    """The PDF for one posting. Raises CoverLetterError when it cannot be made as written."""
    problem = template_errors(template)
    if problem:
        raise CoverLetterError(problem)
    if not template.strip():
        raise CoverLetterError("the cover letter template is empty")
    if not ctx.name.strip():
        raise CoverLetterError("no name in your profile for the top of the letter")
    return pdf_bytes(layout(substitute(template, ctx.company, ctx.role), ctx.name.strip()))


def preview(template: str, name: str, company: str = "Example Co", role: str = "Analyst") -> dict:
    """What Setup shows: the letter for a sample posting, or why it cannot be made."""
    try:
        problem = template_errors(template)
        if problem:
            raise CoverLetterError(problem)
        lines = layout(substitute(template, company, role), name.strip() or "Your Name")
        pdf_bytes(lines)
    except CoverLetterError as exc:
        return {"ok": False, "text": "", "lines": 0, "error": str(exc)}
    return {"ok": True, "text": "\n".join(lines), "lines": len(lines), "error": ""}


# --- per posting ----------------------------------------------------------------------------


def covers_dir() -> Path:
    return paths.data_dir() / "cover_letters"


def pdf_path(ctx: Context) -> Path:
    stem = re.sub(r"[^A-Za-z0-9]+", "_", ctx.name).strip("_") or "Student"
    return covers_dir() / str(ctx.posting_id) / f"{stem}_Cover_Letter.pdf"


def context_for(conn: sqlite3.Connection | None, posting_id: int) -> Context | None:
    """The posting's stored company and title with the profile's name; None when any is
    missing."""
    if conn is None:
        return None
    from jobhunt import setup_state

    row = conn.execute("SELECT company, title FROM postings WHERE id = ?", (posting_id,)).fetchone()
    if row is None:
        return None
    company, role = (str(row[0] or "").strip(), str(row[1] or "").strip())
    name = str(setup_state.read_profile().get("full_name") or "").strip()
    if not company or not role or not name:
        return None
    return Context(company, role, name, posting_id)


def _park(res: Resolution, reason: str) -> Resolution:
    return replace(res, action="ask", value=None, reason=reason)


def attach(
    conn: sqlite3.Connection | None, posting_id: int, resolutions: list[Resolution]
) -> list[Resolution]:
    """Click mode: each cover-letter FILE field the resolver left for the student takes the
    rendered PDF when the checkbox is on, the template is not empty, the posting's company and
    title are known and the PDF was made. Otherwise it stays a question (parks). Any other
    field is returned as it was."""
    config = read_config()
    out: list[Resolution] = []
    ctx: Context | None = None
    rendered: Path | None = None
    failure = ""
    for res in resolutions:
        if res.action != "ask" or res.semantic_key not in (None, "cover_letter") or not is_cover_field(res.field):
            out.append(res)
            continue
        if not config.attach:
            out.append(res)  # off: the form is exactly as it was, "attach by hand"
            continue
        if not config.template.strip():
            out.append(_park(res, "cover letter file: no cover letter written in Setup, attach by hand"))
            continue
        if rendered is None and not failure:
            ctx = context_for(conn, posting_id)
            if ctx is None:
                failure = "the posting's company or job title (or your name) is not known"
            else:
                try:
                    data = render(config.template, ctx)
                    target = pdf_path(ctx)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(data)
                    rendered = target
                except (CoverLetterError, OSError) as exc:
                    failure = str(exc)
        if rendered is None:
            out.append(_park(res, f"cover letter file: {failure}, attach by hand"))
            continue
        out.append(
            replace(res, semantic_key="cover_letter", action="upload", value=str(rendered), reason="")
        )
    return out


def source_for(res: Resolution, ctx: Context | None) -> str:
    """`SOURCE` when `res` is an upload of exactly the letter this module renders for this
    posting into a cover-letter file field; "" for anything else. The check renders again and
    compares bytes, so a path someone else wrote never passes."""
    if (
        res.action != "upload"
        or res.semantic_key != "cover_letter"
        or not is_cover_field(res.field)
        or ctx is None
        or not res.value
    ):
        return ""
    config = read_config()
    if not config.attach or not config.template.strip():
        return ""
    try:
        want = render(config.template, ctx)
        path = Path(str(res.value))
        if path != pdf_path(ctx) or path.read_bytes() != want:
            return ""
    except (CoverLetterError, OSError):
        return ""
    return SOURCE
