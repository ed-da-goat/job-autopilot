"""The Chrome path for docx to PDF: converter order, the HTML it prints, and a real render."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from jobhunt.resume import chrome_pdf, docx_resume

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


def _example_docx(tmp_path: Path) -> Path:
    resume = json.loads((EXAMPLES / "master.example.rm.json").read_text(encoding="utf-8"))
    out, _ = docx_resume.render(resume, EXAMPLES / "resume.example.docx", tmp_path / "r.docx")
    return out


def _world(monkeypatch, tmp_path, *, soffice: bool, word: bool, chrome: bool):
    """Pretend exactly these converters exist."""
    fake = tmp_path / "soffice"
    fake.write_text("#!/bin/sh\necho LibreOffice 1\n" if soffice else "#!/bin/sh\nexit 127\n")
    fake.chmod(0o755)
    monkeypatch.setattr(docx_resume.shutil, "which", lambda name: str(fake) if soffice else None)
    # The `soffice --version` probe: a shell-script stand-in cannot run on Windows, so answer it here.
    monkeypatch.setattr(
        docx_resume.subprocess,
        "run",
        lambda argv, **kw: subprocess.CompletedProcess(argv, 0 if soffice else 127, b"", b""),
    )
    monkeypatch.setattr(docx_resume, "SOFFICE", str(tmp_path / "missing-soffice"))
    monkeypatch.setattr(docx_resume, "WORD_APP", tmp_path if word else tmp_path / "no-word.app")
    monkeypatch.setattr(chrome_pdf, "chrome_available", lambda: chrome)


@pytest.mark.parametrize(
    ("soffice", "word", "chrome", "expected"),
    [
        (True, True, True, "libreoffice"),
        (False, True, True, "word"),
        (False, False, True, "chrome"),
        (False, False, False, None),
    ],
)
def test_converter_order(monkeypatch, tmp_path, soffice, word, chrome, expected):
    _world(monkeypatch, tmp_path, soffice=soffice, word=word, chrome=chrome)
    assert docx_resume.pdf_converter() == expected


def test_require_pdf_converter_accepts_chrome_alone_and_names_it_when_none(monkeypatch, tmp_path):
    _world(monkeypatch, tmp_path, soffice=False, word=False, chrome=True)
    assert docx_resume.require_pdf_converter() == "chrome"
    _world(monkeypatch, tmp_path, soffice=False, word=False, chrome=False)
    with pytest.raises(docx_resume.PdfConverterMissing, match="install Google Chrome"):
        docx_resume.require_pdf_converter()


def test_docx_to_pdf_uses_chrome_when_nothing_else_exists(monkeypatch, tmp_path):
    _world(monkeypatch, tmp_path, soffice=False, word=False, chrome=True)
    seen = []

    def fake_chrome(docx, out_dir):
        seen.append(docx)
        return out_dir / "r.pdf"

    monkeypatch.setattr(chrome_pdf, "docx_to_pdf_chrome", fake_chrome)
    docx = tmp_path / "r.docx"
    docx.write_bytes(b"x")
    assert docx_resume.docx_to_pdf(docx, tmp_path / "out") == tmp_path / "out" / "r.pdf"
    assert seen == [docx]


def test_a_failing_word_falls_through_to_chrome(monkeypatch, tmp_path):
    _world(monkeypatch, tmp_path, soffice=False, word=True, chrome=True)

    def boom(docx, out_dir):
        raise RuntimeError("Word produced nothing")

    monkeypatch.setattr(docx_resume, "_word_to_pdf", boom)
    monkeypatch.setattr(chrome_pdf, "docx_to_pdf_chrome", lambda d, o: o / "r.pdf")
    docx = tmp_path / "r.docx"
    docx.write_bytes(b"x")
    assert docx_resume.docx_to_pdf(docx, tmp_path / "out").name == "r.pdf"


def test_the_html_keeps_name_headings_bullets_dates_and_letter_margins(tmp_path):
    paras, page = chrome_pdf.parse_docx(_example_docx(tmp_path))
    assert (page["w"], page["h"], page["left"]) == (612.0, 792.0, 36.0)
    html = chrome_pdf._html(paras, page, 1.0, 1.2, 1.0)
    assert "ALEX RIVERA" in html and "EXPERIENCE" in html and "SKILLS/INTERESTS" in html
    assert "June 2025 - Present" in html or "June 2025 &ndash; Present" in html or "June 2025" in html
    assert html.count("&bull;") >= 5 and "justify-content:space-between" in html
    assert "size:612pt 792pt" in html


def test_type_never_shrinks_below_the_floor():
    assert chrome_pdf._fit(10.5, 0.0) == chrome_pdf.MIN_PT
    assert chrome_pdf._fit(10.5, 0.5) == chrome_pdf.MIN_PT
    assert chrome_pdf._fit(14.0, 1.0) == 14.0
    assert chrome_pdf._fit(9.0, 0.5) == 9.0  # already under the floor: left alone


def _can_launch_chrome() -> bool:
    pytest.importorskip("playwright.sync_api")
    from playwright.sync_api import sync_playwright

    try:
        with sync_playwright() as pw:
            chrome_pdf._launch(pw).close()
        return True
    except Exception:
        return False


def test_chrome_renders_the_example_resume_to_one_page(tmp_path):
    if not _can_launch_chrome():
        pytest.skip("no Chrome or Chromium can launch here")
    pdf = chrome_pdf.docx_to_pdf_chrome(_example_docx(tmp_path), tmp_path / "out")
    assert pdf.read_bytes().startswith(b"%PDF")
    assert docx_resume.pdf_page_count(pdf) == 1
    if shutil.which("pdftotext"):
        txt = tmp_path / "resume.txt"
        subprocess.run(["pdftotext", "-enc", "UTF-8", str(pdf), str(txt)], capture_output=True, check=True)
        text = txt.read_text(encoding="utf-8")
        assert "ALEX RIVERA" in text and "Operations Analyst" in text


def test_an_overlong_resume_shrinks_and_reports_the_final_page_count(tmp_path):
    if not _can_launch_chrome():
        pytest.skip("no Chrome or Chromium can launch here")
    resume = json.loads((EXAMPLES / "master.example.rm.json").read_text(encoding="utf-8"))
    resume["workExperience"][0]["description"] += [f"Handled workstream number {i} for the team" for i in range(6)]
    docx, _ = docx_resume.render(resume, EXAMPLES / "resume.example.docx", tmp_path / "long.docx", extra_corpus="0 1 2 3 4 5")
    pdf = chrome_pdf.docx_to_pdf_chrome(docx, tmp_path / "out")
    assert docx_resume.pdf_page_count(pdf) == 1


def test_autotailor_pdf_step_works_with_libreoffice_hidden(monkeypatch, tmp_path):
    """The step autotailor runs after rendering: no LibreOffice, no Word, Chrome only."""
    if not _can_launch_chrome():
        pytest.skip("no Chrome or Chromium can launch here")
    from jobhunt import autotailor

    _world(monkeypatch, tmp_path, soffice=False, word=False, chrome=True)
    monkeypatch.setattr(docx_resume, "_soffice_to_pdf", lambda d, o: (_ for _ in ()).throw(FileNotFoundError("soffice")))
    pdf, pages = autotailor._to_pdf(_example_docx(tmp_path), tmp_path)
    assert pages == 1 and pdf.exists()
