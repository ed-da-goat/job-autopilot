"""Real headless Chromium: the rendered cover letter reaches the cover-letter input of a saved
Greenhouse form (dev split of tests/fixtures/forms), and nothing else but the resume is uploaded."""

from __future__ import annotations

from pathlib import Path

from jobhunt.apply_assist import fill, provenance
from tests.test_cover_template import LETTER, URL, _setup, conn, home  # noqa: F401 - fixtures
from tests.test_fill_browser import browser, fast_waits, page  # noqa: F401 - fixtures

FORM = Path(__file__).parent / "fixtures" / "forms" / "dev" / "greenhouse-okta-8229326.html"

_NAMES = "(sel) => Array.from(document.querySelector(sel).files).map(f => f.name)"


def test_cover_letter_input_gets_the_rendered_pdf(page, conn, home, fast_waits, monkeypatch):  # noqa: F811
    _setup()
    resume = home / "Student_Resume.pdf"
    resume.write_bytes(b"%PDF-1.4 the student's own resume")
    monkeypatch.setattr(provenance, "own_resume_path", lambda: resume)
    page.set_content(FORM.read_text(encoding="utf-8"))
    digest = fill.run_assist(page, 1, URL, {}, str(resume), conn=conn, autoapply=True)
    cover = next(o for o in digest.filled if o.field.selector.endswith("cover_letter"))
    assert cover.source == "cover_letter_template" and not cover.error
    assert page.evaluate(_NAMES, "#cover_letter") == ["Jordan_Quill_Cover_Letter.pdf"]
    assert page.evaluate(_NAMES, "#resume") == ["Student_Resume.pdf"]
    uploads = [o for o in digest.filled if o.field.kind == "file"]
    assert {o.field.selector.lstrip("#") for o in uploads} == {"resume", "cover_letter"}


def test_checkbox_off_leaves_the_cover_input_empty(page, conn, home, fast_waits, monkeypatch):  # noqa: F811
    _setup(attach=False)
    resume = home / "Student_Resume.pdf"
    resume.write_bytes(b"%PDF-1.4 the student's own resume")
    monkeypatch.setattr(provenance, "own_resume_path", lambda: resume)
    page.set_content(FORM.read_text(encoding="utf-8"))
    digest = fill.run_assist(page, 1, URL, {}, str(resume), conn=conn, autoapply=True)
    assert page.evaluate(_NAMES, "#cover_letter") == []
    assert page.evaluate(_NAMES, "#resume") == ["Student_Resume.pdf"]
    assert any(r.field.selector.endswith("cover_letter") for r in digest.residual)
