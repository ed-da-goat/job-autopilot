"""Graduation-window and degree-level exclusion: conservative, plain-words reasons."""

import json

import pytest

from jobhunt import gradwindow as g
from jobhunt.scoring import score_posting

MAY_2029 = {"year": 2029, "month": 5, "degree_level": "bachelor"}
MAY_2028 = {"year": 2028, "month": 5, "degree_level": "bachelor"}

EXCLUDED_2029 = [
    "Expected to graduate between Fall 2027 and Summer 2028, and enrolled at an accredited college.",
    "Currently pursuing a degree, graduating between [December 2027 and June 2028].",
    "Enrolled in a college or university, graduating in December 2027 or May 2028, with a 3.5 GPA.",
    "Currently pursuing a bachelor's degree with graduation between December 2027 - December 2028.",
    "Must be planning on graduating in 2028.",
    "Rising juniors, or students expected to be ready for full time employment between December 2027 - June 2028",
    "Graduating in 2028 with a BSc degree, preferably in mathematics.",
    "Expected graduation between December 2026 and December 2027.",
    "Class of 2027 only.",
    "Graduating no later than December 2028.",
]
KEPT_2029 = [
    "Pursuing a bachelor's degree; graduation date of December 2027 or later.",
    "Intern/Freshman/Sophomore: $50 hourly pay band.",
    "Rising juniors and seniors are encouraged to apply for our Summer 2027 internship.",
    "Graduating in 2028 or 2029.",
    "Graduating between December 2027 and June 2029.",
    "Students graduating in 2029 are welcome.",
    "We are a graduate-friendly team. The Summer 2027 internship runs May to August 2027.",
    "Preferred qualifications: expected 2027 graduation date.",
    "Graduating students for our Summer 2027 internship program.",
    "Open to anyone graduating after December 2027.",
    "",
]


@pytest.mark.parametrize("text", EXCLUDED_2029)
def test_excluded_for_may_2029(text):
    reason = g.check_posting("intern", text.lower(), MAY_2029)
    assert reason and reason.startswith("grad_window: wants grads ")
    assert reason.endswith("; you graduate May 2029")


@pytest.mark.parametrize("text", KEPT_2029)
def test_kept_for_may_2029(text):
    assert g.check_posting("intern", text.lower(), MAY_2029) is None


def test_reason_plain_words():
    reason = g.check_posting("intern", "graduating between december 2027 and june 2028.", MAY_2029)
    assert reason == "grad_window: wants grads Dec 2027 to Jun 2028; you graduate May 2029"


def test_2028_grad_keeps_zoox_and_anduril():
    zoox = "expected to graduate between fall 2027 and summer 2028, and enrolled at a college."
    anduril = "graduating between [december 2027 and june 2028]"
    assert g.check_posting("intern", zoox, MAY_2028) is None
    assert g.check_posting("intern", anduril, MAY_2028) is None
    assert g.check_posting("intern", "must be planning on graduating in 2028.", MAY_2028) is None
    assert g.check_posting("intern", "graduating in december 2027 or may 2028", MAY_2028) is None


def test_another_clause_admitting_student_keeps_posting():
    text = "graduating in 2028. graduate students graduating in 2029 may also apply."
    assert g.check_posting("intern", text, MAY_2029) is None


def test_no_graduation_date_does_nothing():
    text = "graduating in 2028. currently enrolled in a full-time mba program."
    assert g.check_posting("2027 summer intern, mba", text, None) is None


@pytest.mark.parametrize(
    "title,text",
    [
        ("2027 summer intern, mba, operations planning", ""),
        ("intern", "currently enrolled in a full-time mba program."),
        ("intern", "you are currently pursuing a master's or phd degree in a quantitative field."),
    ],
)
def test_graduate_degree_only_excluded_for_bachelors(title, text):
    reason = g.check_posting(title, text, MAY_2029)
    assert reason and reason.startswith("grad_degree: wants ")
    assert reason.endswith("you are a bachelor's student")


@pytest.mark.parametrize(
    "title,text",
    [
        ("intern", "pursuing a bachelor's or master's degree."),
        ("intern, bs/ms/phd", ""),
        ("intern", "a master's degree is a plus."),
        ("intern", "our engineers hold advanced degrees. master's preferred."),
        ("intern", ""),
    ],
)
def test_degree_ambiguous_kept(title, text):
    assert g.check_posting(title, text, MAY_2029) is None


def test_mba_student_keeps_mba_posting():
    mba = {"year": 2027, "month": 5, "degree_level": "mba"}
    assert g.check_posting("2027 summer intern, mba", "currently enrolled in a full-time mba program.", mba) is None


def test_degree_level_of():
    assert g.degree_level_of("B.S.") == "bachelor"
    assert g.degree_level_of("State University (B.S. in Industrial Engineering, expected May 2029)") == "bachelor"
    assert g.degree_level_of("M.S.") == ""
    assert g.degree_level_of("MBA") == ""


def _posting(description):
    raw = {"content": description, "updated_at": "2027-01-01T00:00:00Z"}
    return {
        "title": "Software Engineer", "source": "greenhouse", "status": "active",
        "raw_json": json.dumps(raw), "location": "Remote",
    }


def test_score_posting_excludes_with_rubric_grad_window():
    from jobhunt.rubric import DEFAULT_RUBRIC_PATH, _load

    rubric = {**_load(DEFAULT_RUBRIC_PATH), "grad_window": MAY_2029}
    out = score_posting(_posting("<p>Graduating in 2028 with a BS.</p>"), rubric, None)
    assert out["excluded"] and out["exclude_reason"].startswith("grad_window:")
    out = score_posting(_posting("<p>Graduating in 2028 with a BS.</p>"), _load(DEFAULT_RUBRIC_PATH), None)
    assert not (out["excluded"] and str(out["exclude_reason"]).startswith("grad_window"))


def test_load_candidate_prefers_prefs_then_sidecar(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from jobhunt.eligibility import StandingAnswers

    def SearchPreferences(**kw):  # noqa: N802
        return SimpleNamespace(**{"standing_answers": StandingAnswers(), **kw})

    prefs = SearchPreferences(standing_answers=StandingAnswers(graduation="2029-05", degree_level="bachelor"))
    assert g.load_candidate(prefs) == MAY_2029
    from jobhunt import setup_state

    monkeypatch.setattr(setup_state, "_sidecar", lambda: {"grad_month": 12, "grad_year": 2027})
    assert g.load_candidate(SearchPreferences()) == {"year": 2027, "month": 12, "degree_level": ""}
    monkeypatch.setattr(setup_state, "_sidecar", lambda: {})
    assert g.load_candidate(SearchPreferences()) is None
