"""Structure-my-resume: the faithfulness gate and the save rules. The AI is a stub."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
from jobhunt.resume import structure

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE_DOCX = ROOT / "examples" / "resume.example.docx"
EXAMPLE_MASTER = json.loads((ROOT / "examples" / "master.example.rm.json").read_text(encoding="utf-8"))


@pytest.fixture
def source_text() -> str:
    return structure.extract_text(EXAMPLE_DOCX)


def _stub(master: dict, seen: list | None = None):
    def complete(prompt, **kwargs):
        if seen is not None:
            seen.append((prompt, kwargs))
        return "```json\n" + json.dumps(master) + "\n```"

    return complete


def test_gate_accepts_the_example_personas_real_content(source_text):
    master = structure.normalise(copy.deepcopy(EXAMPLE_MASTER))
    assert structure.faithfulness_problems(master, source_text) == []


def test_gate_rejects_an_invented_bullet(source_text):
    master = copy.deepcopy(EXAMPLE_MASTER)
    invented = "Led a 40-person team to a $2M revenue increase"
    master["workExperience"][0]["description"].append(invented)
    problems = structure.faithfulness_problems(structure.normalise(master), source_text)
    assert len(problems) == 1
    assert "workExperience[0].description[3]" in problems[0] and invented[:30] in problems[0]


@pytest.mark.parametrize(
    "edit",
    [
        lambda m: m["workExperience"][0].update(company="Acme Rockets"),
        lambda m: m["workExperience"][1].update(title="Chief Technology Officer"),
        lambda m: m["education"][0].update(institution="Harvard University"),
        lambda m: m["workExperience"][0].update(years="June 2019 - Present"),
    ],
)
def test_gate_rejects_invented_company_title_school_and_date(source_text, edit):
    master = copy.deepcopy(EXAMPLE_MASTER)
    edit(master)
    assert structure.faithfulness_problems(structure.normalise(master), source_text)


def test_gate_ignores_case_punctuation_and_line_wraps():
    text = "Cut the nightly job from 40 minutes to 15 minutes by batch-\ning writes – fast."
    master = {"a": ["cut the nightly job from 40 minutes to 15 minutes by batching writes - FAST"]}
    assert structure.faithfulness_problems(master, text) == []


def test_short_values_need_word_boundaries():
    assert structure.faithfulness_problems({"a": "Remote"}, "Remote work") == []
    assert structure.faithfulness_problems({"a": "Remote"}, "Remotely located") != []


def test_structure_saves_only_a_faithful_master(tmp_path):
    out = tmp_path / "master.rm.json"
    seen = []
    result = structure.structure_resume(EXAMPLE_DOCX, out=out, complete=_stub(EXAMPLE_MASTER, seen))
    assert result.ok and result.path == out
    assert json.loads(out.read_text(encoding="utf-8"))["personalInfo"]["name"] == "Alex Rivera"
    prompt, kwargs = seen[0]
    assert "<resume>" in prompt and "ALEX RIVERA" in prompt and kwargs["json"] is True


def test_structure_saves_nothing_when_a_line_is_invented(tmp_path):
    master = copy.deepcopy(EXAMPLE_MASTER)
    master["workExperience"][0]["description"][0] = "Invented a perpetual motion machine"
    out = tmp_path / "master.rm.json"
    result = structure.structure_resume(EXAMPLE_DOCX, out=out, complete=_stub(master))
    assert not result.ok and not out.exists()
    assert any("perpetual motion" in p for p in result.problems)


def test_existing_master_is_never_overwritten_without_force(tmp_path):
    out = tmp_path / "master.rm.json"
    out.write_text("{}", encoding="utf-8")
    with pytest.raises(structure.StructureError, match="already exists"):
        structure.structure_resume(EXAMPLE_DOCX, out=out, complete=_stub(EXAMPLE_MASTER))
    assert out.read_text(encoding="utf-8") == "{}"
    assert structure.structure_resume(EXAMPLE_DOCX, out=out, complete=_stub(EXAMPLE_MASTER), force=True).ok
    assert out.with_name("master.rm.json.bak").read_text(encoding="utf-8") == "{}"


def test_bad_replies_are_plain_errors(tmp_path):
    for reply in ("no json here", "{not json}", '["a"]', '{"personalInfo": {"name": "x"}}'):
        with pytest.raises(structure.StructureError):
            structure.structure_resume(EXAMPLE_DOCX, out=tmp_path / "m.json", complete=lambda p, **k: reply)


def test_structure_never_touches_resume_mode(tmp_path, monkeypatch):
    from jobhunt import eligibility

    before = eligibility.user_preferences().resume
    structure.structure_resume(EXAMPLE_DOCX, out=tmp_path / "m.json", complete=_stub(EXAMPLE_MASTER))
    assert eligibility.user_preferences().resume == before
    assert before.mode == ""


def test_no_ai_is_a_plain_error(tmp_path, monkeypatch):
    from jobhunt import eligibility
    from jobhunt.connectors import ai

    monkeypatch.setattr(ai, "_config", lambda cfg=None: eligibility.AIConfig(backend="none"))
    with pytest.raises(structure.StructureError, match="needs an AI tool"):
        structure.structure_resume(EXAMPLE_DOCX, out=tmp_path / "m.json")


def test_pdf_text_via_pypdf(tmp_path):
    pytest.importorskip("pypdf")
    from pypdf import PdfWriter

    pdf = tmp_path / "r.pdf"
    writer = PdfWriter()
    writer.add_blank_page(200, 200)
    with pdf.open("wb") as handle:
        writer.write(handle)
    with pytest.raises(structure.StructureError, match="almost no text"):
        structure.extract_text(pdf)
