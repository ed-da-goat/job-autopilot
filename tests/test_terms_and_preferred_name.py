"""Internship term filter (jobhunt/terms.py) and the optional preferred name."""

from __future__ import annotations

import json
import tomllib

import pytest

from jobhunt import eligibility, setup_state, terms
from jobhunt.apply_assist import profile_store, solve
from jobhunt.apply_assist.keys import classify
from jobhunt.apply_assist.schema import FieldSpec
from jobhunt.rubric import DEFAULT_RUBRIC_PATH, _load
from jobhunt.scoring import score_posting

from tests.test_setup_state import STUDENT, conn, home  # noqa: F401  (fixtures)

SUMMER = ("summer",)


@pytest.mark.parametrize(
    "title, reason",
    [
        ("Quality Engineering Intern Spring 2027", "term: Spring 2027 only; you chose Summer"),
        ("Manufacturing Engineering Intern (Winter/Spring 2027)", "term: Winter/Spring 2027 only; you chose Summer"),
        ("Winter 2027 Business Operations Engineer Co-op", "term: Winter 2027 only; you chose Summer"),
        ("Spring/Fall 2027 co-op", "term: Spring/Fall 2027 only; you chose Summer"),
    ],
)
def test_excluded_when_every_named_term_is_outside_the_choice(title, reason):
    assert terms.check_posting(title.lower(), "", SUMMER) == reason


@pytest.mark.parametrize(
    "title",
    [
        "Supply Chain Intern Summer 2027",
        "Flight Operations Intern - Spring/Summer/Fall 2027",
        "2027 Supply Chain Intern",
        "Supply Chain Intern",
        "Software Engineer Intern - Spring Boot",
        "Fall Protection Engineering Intern",
        "Spring Boot Developer Intern",
    ],
)
def test_kept(title):
    assert terms.check_posting(title.lower(), "", SUMMER) is None


def test_season_closing_an_intern_title_counts():
    assert terms.check_posting("operations intern (fall)", "", SUMMER) == "term: Fall only; you chose Summer"
    assert terms.check_posting("intern - spring", "", SUMMER) == "term: Spring only; you chose Summer"


def test_description_sentence_decides_only_when_the_title_names_nothing():
    desc = "this internship is a spring 2027 term. you will build things."
    assert terms.check_posting("supply chain intern", desc, SUMMER) == "term: Spring 2027 only; you chose Summer"
    # a title naming a chosen term wins over the description
    assert terms.check_posting("supply chain intern summer 2027", desc, SUMMER) is None
    # unclear sentences do not count
    assert terms.check_posting("supply chain intern", "apply by spring 2027 for this internship.", SUMMER) is None
    assert terms.check_posting("supply chain intern", "interns from fall 2026 now work in sales.", SUMMER) is None
    assert terms.check_posting("supply chain intern", "this internship runs in spring and summer 2027.", SUMMER) is None


def test_defaults_change_nothing():
    for chosen in (None, (), [], ("summer", "fall", "spring", "winter")):
        assert terms.check_posting("quality intern spring 2027", "", chosen) is None
    assert terms.load_terms(None) == () and terms.load_terms(["fall", "summer", "spring", "winter"]) == ()
    with pytest.raises(ValueError):
        terms.load_terms(["monsoon"])


def _posting(title, body=""):
    return {
        "status": "active", "source": "greenhouse", "title": title, "location": "Remote",
        "raw_json": json.dumps({"title": title, "content": f"<p>{body}</p>"}),
    }


def test_score_posting_applies_the_rubric_terms_and_default_is_unchanged():
    base = _load(DEFAULT_RUBRIC_PATH)
    base = {**base, "keywords": {**base["keywords"], "hard_filter_intern": []}}  # an internship lane
    row = _posting("Software Engineer Intern Spring 2027")
    out = score_posting(row, {**base, "terms": ["summer"]}, None)
    assert out["excluded"] and out["exclude_reason"] == "term: Spring 2027 only; you chose Summer"
    out = score_posting(row, base, None)
    assert not str(out["exclude_reason"] or "").startswith("term:")
    out = score_posting(_posting("Software Engineer Intern Summer 2027"), {**base, "terms": ["summer"]}, None)
    assert not str(out["exclude_reason"] or "").startswith("term:")


def test_search_terms_round_trip(home, conn):  # noqa: F811
    search = {"field": "industrial", "seeking": ["internship"], "locations": [], "remote_ok": True}
    assert setup_state.read_search()["terms"] == []
    state = setup_state.save_search(conn, {**search, "terms": ["summer"]})
    assert state["search"]["terms"] == ["summer"]
    path = home / setup_state.PREFS_REL
    assert tomllib.loads(path.read_text(encoding="utf-8"))["terms"] == ["summer"]
    assert eligibility.load_preferences(path).terms == ("summer",)
    setup_state.save_search(conn, {**search, "terms": ["summer", "fall", "spring", "winter"]})
    assert "terms" not in tomllib.loads(path.read_text(encoding="utf-8"))
    setup_state.save_search(conn, search)  # absent means every term
    assert setup_state.read_search()["terms"] == []
    with pytest.raises(setup_state.SetupInputError) as exc:
        setup_state.validate_search({**search, "terms": ["monsoon"]})
    assert set(exc.value.errors) == {"terms"}


def test_load_rubric_carries_the_chosen_terms(home, conn, monkeypatch):  # noqa: F811
    from jobhunt import rubric

    monkeypatch.setattr(eligibility, "LOCAL_PREFERENCES_PATH", home / setup_state.PREFS_REL)
    monkeypatch.setattr(rubric, "LOCAL_RUBRIC_PATH", home / "data" / "none.json")

    search = {"field": "industrial", "seeking": ["internship"], "locations": [], "remote_ok": True}
    setup_state.save_search(conn, {**search, "terms": ["summer"]})
    assert rubric.load_rubric()["terms"] == ["summer"]


def test_profile_preferred_name_round_trip(home, conn):  # noqa: F811
    assert setup_state.validate_profile(STUDENT)["preferred_name"] == ""
    payload = {**STUDENT, "preferred_name": "Jo"}
    setup_state.save_profile(conn, payload)
    assert setup_state.read_profile()["preferred_name"] == "Jo"
    assert profile_store.get_answers(conn)["preferred_name"] == "Jo"
    assert setup_state.read_profile()["full_name"] == "Jordan Quill"
    setup_state.save_profile(conn, STUDENT)  # blank clears it
    assert setup_state.read_profile()["preferred_name"] == ""


ANSWERS = {"first_name": "Jordan", "last_name": "Quill", "full_name": "Jordan Quill", "preferred_name": "Jo"}


def _fill(label):
    field = FieldSpec(selector="#f", kind="text", label=label, required=True)
    (res,) = solve.resolve([field], ANSWERS, "", None, None, autoapply=True)
    return res.value


@pytest.mark.parametrize(
    "label, value",
    [
        ("Preferred first name", "Jo"),
        ("Preferred Name", "Jo"),
        ("Nickname", "Jo"),
        ("Legal First Name", "Jordan"),
        ("Legal first name (not your preferred name)", "Jordan"),
        ("Legal first name, not your nickname", "Jordan"),
        ("Full legal name as it appears on your government ID", "Jordan Quill"),
        ("First Name", "Jordan"),
        ("Last Name", "Quill"),
    ],
)
def test_name_boxes(label, value):
    assert _fill(label) == value


def test_classify_nickname():
    assert classify(FieldSpec(selector="#f", kind="text", label="Nickname")) == "preferred_name"
