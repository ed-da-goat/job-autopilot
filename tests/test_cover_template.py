"""The student's own cover-letter template: placeholders, the one-page PDF, the fill and the gate.

No model, network or real site is touched. The page is a fake that records the files it is given.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from jobhunt import db, setup_state
from jobhunt.apply_assist import cover_template, fill, provenance, submit
from jobhunt.apply_assist.schema import FieldSpec, FillOutcome, Resolution
from tests.test_setup_state import STUDENT

URL = "https://boards.greenhouse.io/acme/jobs/1"
LETTER = "Dear {{company}} team,\n\nI am applying for the {{role}} role.\n\nThank you."
RESUME = FieldSpec(selector="#resume", kind="file", label="Resume/CV", name="resume", required=True)


def _file(label: str, selector: str = "#f", **kw) -> FieldSpec:
    return FieldSpec(selector=selector, kind="file", label=label, name=selector.strip("#"), **kw)


COVER = _file("Cover Letter", "#cover")


class _Locator:
    def __init__(self):
        self.files: list[str] = []

    @property
    def first(self):
        return self

    def set_input_files(self, path, **kwargs):
        self.files.append(path)


class _Page:
    def __init__(self):
        self.locators: dict[str, _Locator] = {}

    def locator(self, selector):
        return self.locators.setdefault(selector, _Locator())

    def evaluate(self, script, arg=None):
        files = self.locators[arg[1]].files
        return Path(files[-1]).name if files else ""


@pytest.fixture
def home(tmp_path, monkeypatch):
    root = tmp_path / "home"
    root.mkdir()
    monkeypatch.setenv("JOBHUNT_HOME", str(root))
    return root


@pytest.fixture
def conn(home):
    connection = db.connect(home / "data" / "t.db")
    connection.execute(
        "INSERT INTO postings (id, source, source_posting_id, company, title, first_seen_at, last_seen_at) "
        "VALUES (1, 'greenhouse', 'x1', 'Acme Robotics', 'Data Analyst Intern', '2026-12-01', '2026-12-01')"
    )
    connection.commit()
    setup_state.save_profile(connection, STUDENT)
    try:
        yield connection
    finally:
        connection.close()


def _setup(template: str = LETTER, attach: bool = True) -> None:
    setup_state._write_sidecar(cover_letter={"template": template, "attach": attach})


def _run(conn, tmp_path, monkeypatch, *fields, posting_id=1):
    resume = tmp_path / "Resume.pdf"
    resume.write_bytes(b"%PDF-1.4 fake resume")
    monkeypatch.setattr(fill, "scan_fields", lambda page, **kw: list(fields) or [RESUME, COVER])
    monkeypatch.setattr(fill, "_pause", lambda seconds: None)
    monkeypatch.setattr(provenance, "own_resume_path", lambda: resume)
    page = _Page()
    digest = fill.run_assist(page, posting_id, URL, {}, str(resume), conn=conn, autoapply=True)
    return digest, page


def _outcome(digest, selector):
    return next((o for o in digest.filled if o.field.selector == selector), None)


def _asked(digest, selector):
    return next((r for r in digest.residual if r.field.selector == selector), None)


# --- placeholders -------------------------------------------------------------------------


def test_placeholders_are_filled_and_nothing_else_changes():
    out = cover_template.substitute(LETTER, "Acme Robotics", "Data Analyst Intern")
    assert out == (
        "Dear Acme Robotics team,\n\nI am applying for the Data Analyst Intern role.\n\nThank you."
    )
    # a value that looks like a placeholder is not expanded a second time
    assert cover_template.substitute("{{company}}", "{{role}}", "R") == "{{role}}"


@pytest.mark.parametrize("bad", ["Hi {{name}}", "Hi {{ company }}", "Hi {{Company}}", "x {{company}", "x }} y", "{{}}"])
def test_any_other_placeholder_is_rejected(bad):
    assert cover_template.template_errors(bad) != ""
    with pytest.raises(cover_template.CoverLetterError):
        cover_template.render(bad, cover_template.Context("A", "B", "Jordan Quill", 1))


def test_the_two_placeholders_are_accepted():
    assert cover_template.template_errors(LETTER) == ""


# --- the PDF ------------------------------------------------------------------------------


def test_pdf_is_one_page_with_the_name_on_top_and_is_repeatable():
    ctx = cover_template.Context("Acme Robotics", "Data Analyst Intern", "Jordan Quill", 1)
    data = cover_template.render(LETTER, ctx)
    assert data.startswith(b"%PDF-1.4") and data.rstrip().endswith(b"%%EOF")
    assert data.count(b"/Type /Page ") == 1 and b"/Count 1" in data
    assert data.index(b"(Jordan Quill)") < data.index(b"(Dear Acme Robotics team,)")
    assert data == cover_template.render(LETTER, ctx)


def test_a_letter_over_one_page_never_renders_truncated():
    ctx = cover_template.Context("A", "B", "Jordan Quill", 1)
    long_letter = "\n".join(f"Line {n} of my letter." for n in range(cover_template.MAX_LINES))
    with pytest.raises(cover_template.CoverLetterError, match="one page"):
        cover_template.render(long_letter, ctx)
    just_fits = "\n".join(f"Line {n}" for n in range(cover_template.MAX_LINES - 2))
    assert b"Line %d" % (cover_template.MAX_LINES - 3) in cover_template.render(just_fits, ctx)


def test_overflow_parks_the_form_and_writes_nothing(conn, tmp_path, monkeypatch):
    _setup("\n".join(f"Line {n}" for n in range(80)))
    digest, page = _run(conn, tmp_path, monkeypatch)
    asked = _asked(digest, "#cover")
    assert asked is not None and "one page" in asked.reason and _outcome(digest, "#cover") is None
    assert not list(cover_template.covers_dir().glob("**/*.pdf"))


def test_a_character_the_pdf_cannot_hold_parks():
    ctx = cover_template.Context("A", "B", "Jordan Quill", 1)
    with pytest.raises(cover_template.CoverLetterError):
        cover_template.render("Hello 中文", ctx)


# --- the fill -----------------------------------------------------------------------------


def test_a_cover_letter_field_gets_the_rendered_pdf(conn, tmp_path, monkeypatch):
    _setup()
    digest, page = _run(conn, tmp_path, monkeypatch)
    outcome = _outcome(digest, "#cover")
    assert outcome is not None and not outcome.error
    assert outcome.source == "cover_letter_template" and outcome.semantic_key == "cover_letter"
    sent = Path(page.locators["#cover"].files[-1])
    assert sent.parent.parent == cover_template.covers_dir() and sent.suffix == ".pdf"
    assert b"(Dear Acme Robotics team,)" in sent.read_bytes()
    assert b"(I am applying for the Data Analyst Intern role.)" in sent.read_bytes()
    # the resume still goes to the resume field, unchanged
    assert _outcome(digest, "#resume").source == "resume"


@pytest.mark.parametrize(
    "label",
    ["Transcript", "Portfolio", "Writing Sample", "Additional documents", "Resume and cover letter",
     "Cover letter or transcript", "Upload your code sample"],
)
def test_other_files_stay_parked_while_the_cover_field_is_filled(conn, tmp_path, monkeypatch, label):
    _setup()
    other = _file(label, "#other")
    digest, page = _run(conn, tmp_path, monkeypatch, RESUME, COVER, other)
    assert _outcome(digest, "#cover").source == "cover_letter_template"  # control: the feature is live
    assert _outcome(digest, "#other") is None and "#other" not in page.locators
    assert _asked(digest, "#other") is not None


@pytest.mark.parametrize("label", ["Cover Letter", "cover letter", "Letter of interest", "Motivation letter"])
def test_the_four_cover_letter_labels_are_cover_fields(label):
    assert cover_template.is_cover_field(_file(label))
    assert not cover_template.is_cover_field(replace(_file(label), kind="textarea"))


def test_checkbox_off_parks_but_on_attaches(conn, tmp_path, monkeypatch):
    _setup(attach=False)
    digest, page = _run(conn, tmp_path, monkeypatch)
    asked = _asked(digest, "#cover")
    assert asked is not None and asked.reason == "cover letter file \u2014 attach by hand"
    assert "#cover" not in page.locators
    _setup(attach=True)
    digest, page = _run(conn, tmp_path, monkeypatch)
    assert _outcome(digest, "#cover") is not None


@pytest.mark.parametrize("template", ["", "   \n  "])
def test_an_empty_template_parks(conn, tmp_path, monkeypatch, template):
    _setup(template=template, attach=True)
    digest, page = _run(conn, tmp_path, monkeypatch)
    asked = _asked(digest, "#cover")
    assert asked is not None and "no cover letter written" in asked.reason and "#cover" not in page.locators
    _setup()
    assert _outcome(_run(conn, tmp_path, monkeypatch)[0], "#cover") is not None


def test_an_unknown_company_or_title_parks(conn, tmp_path, monkeypatch):
    _setup()
    conn.execute("UPDATE postings SET title = '' WHERE id = 1")
    conn.commit()
    digest, page = _run(conn, tmp_path, monkeypatch)
    asked = _asked(digest, "#cover")
    assert asked is not None and "not known" in asked.reason and "#cover" not in page.locators
    conn.execute("UPDATE postings SET title = 'Analyst', company = NULL WHERE id = 1")
    conn.commit()
    assert _asked(_run(conn, tmp_path, monkeypatch)[0], "#cover") is not None
    assert _asked(_run(conn, tmp_path, monkeypatch, posting_id=99)[0], "#cover") is not None


def test_the_handoff_lane_does_not_use_the_template(conn, tmp_path, monkeypatch):
    _setup()
    called = []
    monkeypatch.setattr(cover_template, "attach", lambda *a, **k: called.append(1) or a[2])
    resume = tmp_path / "Resume.pdf"
    resume.write_bytes(b"%PDF-1.4 fake resume")
    monkeypatch.setattr(fill, "scan_fields", lambda page, **kw: [RESUME, COVER])
    monkeypatch.setattr(fill, "_pause", lambda seconds: None)
    fill.run_assist(_Page(), 1, URL, {}, str(resume), conn=conn, autoapply=True, type_drafts=True)
    assert called == []


# --- the gate -----------------------------------------------------------------------------


def _upload(field: FieldSpec, key: str, source: str) -> FillOutcome:
    return FillOutcome(field=field, semantic_key=key, value="/x/Cover_Letter.pdf", readback="Cover_Letter.pdf",
                       committed=True, source=source)


def test_the_gate_refuses_a_cover_letter_source_on_a_non_cover_field():
    src = "cover_letter_template"
    assert provenance.source_permitted(src, "file", "cover_letter")
    for kind, key in (("file", "resume"), ("file", None), ("file", "transcript"), ("text", "cover_letter"),
                      ("textarea", "cover_letter"), ("text", "first_name")):
        assert not provenance.source_permitted(src, kind, key), (kind, key)
    # the old sources are unchanged
    assert provenance.source_permitted("resume", "file", "resume") and not provenance.source_permitted("", "file", "resume")
    digest = type("D", (), {})()
    digest.filled = [_upload(_file("Transcript"), "resume", src), _upload(COVER, "cover_letter", src)]
    blockers = submit._honesty_blockers(digest)
    assert len(blockers) == 1 and "Transcript" in blockers[0]


def test_park_unsourced_keeps_the_cover_upload_and_parks_the_same_source_elsewhere():
    src = "cover_letter_template"
    keep = Resolution(COVER, "cover_letter", "upload", value="/x.pdf", source=src)
    wrong = Resolution(_file("Transcript"), "resume", "upload", value="/x.pdf", source=src)
    out = provenance.park_unsourced([keep, wrong])
    assert out[0].action == "upload" and out[1].action == "ask"


def test_a_forged_path_or_other_pdf_gets_no_source(conn, home):
    _setup()
    ctx = cover_template.context_for(conn, 1)
    other = home / "other.pdf"
    other.write_bytes(b"%PDF-1.4 something the student did not write")
    forged = Resolution(COVER, "cover_letter", "upload", value=str(other))
    assert provenance.source_of(forged, {}, None, ctx) == ""
    good = cover_template.attach(conn, 1, [Resolution(COVER, None, "ask", reason="x")])[0]
    assert provenance.source_of(good, {}, None, ctx) == "cover_letter_template"
    cover_template.pdf_path(ctx).write_bytes(b"%PDF-1.4 edited")
    assert provenance.source_of(good, {}, None, ctx) == ""
    # switching it off after the render removes the source too
    cover_template.pdf_path(ctx).write_bytes(cover_template.render(LETTER, ctx))
    _setup(attach=False)
    assert provenance.source_of(good, {}, None, ctx) == ""


def test_a_file_input_labelled_attach_is_judged_by_its_name_and_id():
    named = FieldSpec(selector="#a", kind="file", label="Attach", name="cover_letter", elem_id="cover_letter")
    assert cover_template.is_cover_field(named)
    assert not cover_template.is_cover_field(replace(named, name="transcript", elem_id="transcript"))
    assert not cover_template.is_cover_field(replace(named, label="Attach your transcript"))
    assert not cover_template.is_cover_field(FieldSpec(selector="#a", kind="file", label="Attach", name="file"))
