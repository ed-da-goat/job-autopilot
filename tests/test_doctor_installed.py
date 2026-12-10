"""`jobhunt doctor` for an installed program (no source checkout) speaks to a student."""

from __future__ import annotations

import pytest
from typer.testing import CliRunner

from jobhunt import paths
from jobhunt import setup_wizard as sw
from jobhunt.cli import app
from jobhunt.resume import docx_resume

runner = CliRunner()
FORBIDDEN = ("uv run", "make ", "python -m", "Node", "node", "FAIL")


@pytest.fixture
def installed(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    pkg = tmp_path / "pkg"
    (pkg / "web" / "static" / "spa").mkdir(parents=True)
    (pkg / "web" / "static" / "spa" / "index.html").write_text("<html></html>")
    monkeypatch.setattr(paths, "checkout_root", lambda: None)
    monkeypatch.setattr(paths, "PACKAGE_DIR", pkg)
    monkeypatch.setattr(sw, "REPO_ROOT", home)
    monkeypatch.setattr(docx_resume, "pdf_converter", lambda: "libreoffice")
    return home


def test_installed_doctor_on_an_empty_home_has_no_developer_words(installed):
    result = runner.invoke(app, ["doctor"])
    assert result.exit_code == 0, result.output
    for word in FORBIDDEN:
        assert word not in result.output, (word, result.output)
    assert "jobhunt ui" in result.output
    assert "not set up yet" in result.output
    for name in ("PROFILE.md", "facts.local", "resume.local.docx", "master.rm.json"):
        assert name not in result.output
    checks = {c.name: c for c in sw.run_doctor(installed)}
    assert checks["local files"].status == "warn" and "node" not in checks
    assert checks["web page"].detail == "built in"


def test_installed_doctor_ok_once_setup_files_exist(installed):
    for rel in (sw.ANSWERS_LOCAL, sw.PREFS_LOCAL, sw.BASE_PDF_RELATIVE):
        (installed / rel).parent.mkdir(parents=True, exist_ok=True)
        (installed / rel).write_text("x")
    checks = {c.name: c for c in sw.run_doctor(installed)}
    assert checks["local files"].status == "ok"
