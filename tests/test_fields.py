"""Field presets and `seeking`: parsing, scoring, the lane, the feeds and the general seed list.

`field` and `seeking` are top-level keys in the search preferences. Unset, behaviour is the
original software/new-grad search, so the last tests pin today's scores.
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from jobhunt import db as db_module
from jobhunt import eligibility, fields, rubric as rubric_module, scoring, seed
from jobhunt import finai as finai_module
from jobhunt.eligibility import SearchPreferences

ROOT = Path(__file__).resolve().parents[1]


def use_prefs(monkeypatch, tmp_path, text: str | None):
    """Point the active preferences at a file holding `text` (None: no file at all)."""
    path = tmp_path / "search-preferences.local.toml"
    path.unlink(missing_ok=True)
    if text is not None:
        path.write_text("version = 1\n" + text, encoding="utf-8")
    monkeypatch.setattr(eligibility, "LOCAL_PREFERENCES_PATH", path)
    return path


def posting(title: str, description: str = "") -> dict:
    return {
        "id": 1, "source": "greenhouse", "title": title, "status": "active", "company": "Acme",
        "raw_json": json.dumps({"content": description}),
    }


def score(title: str, description: str = "") -> dict:
    return scoring.score_posting(posting(title, description), rubric_module.load_rubric(), None)


IE = "Excel SQL lean six sigma supply chain forecasting inventory planning. Bachelor's degree."
FIN = "Excel financial modeling valuation accounting capital markets forecasting. Bachelor's degree."
ME = "SolidWorks CAD GD&T ANSYS FEA prototyping manufacturing. Bachelor's degree."


# ------------------------------------------------------------- presets -----


def test_presets_cover_the_majors_and_are_complete():
    assert len(fields.PRESETS) >= 10
    for must in ("software", "industrial", "mechanical", "finance", "civil", "biomedical", "accounting"):
        assert must in fields.PRESETS
    for preset_id, preset in fields.PRESETS.items():
        assert preset.id == preset_id and preset.label
        assert preset.target_roles and preset.include_title_terms and preset.skill_terms
        assert preset.muse_categories and preset.search_queries


def test_get_and_list_presets():
    assert fields.get("industrial").id == "industrial"
    assert ("industrial", fields.get("industrial").label) in fields.list_presets()
    with pytest.raises(ValueError, match="unknown field 'nope'.*industrial"):
        fields.get("nope")


# ------------------------------------------------------------ parsing ------


def test_unset_field_and_seeking_load_as_empty(monkeypatch, tmp_path):
    use_prefs(monkeypatch, tmp_path, "")
    prefs = eligibility.load_preferences()
    assert prefs.field_id == "" and prefs.seeking == ()


def test_field_and_seeking_load(monkeypatch, tmp_path):
    use_prefs(monkeypatch, tmp_path, 'field = "industrial"\nseeking = ["internship", "new_grad"]\n')
    prefs = eligibility.load_preferences()
    assert prefs.field_id == "industrial"
    assert prefs.seeking == ("internship", "new_grad")
    assert prefs.target_roles == fields.get("industrial").target_roles  # the preset beats target_roles


def test_unknown_field_and_bad_seeking_fail_loudly(monkeypatch, tmp_path):
    use_prefs(monkeypatch, tmp_path, 'field = "underwater basket weaving"\n')
    with pytest.raises(ValueError, match="unknown field"):
        eligibility.load_preferences()
    use_prefs(monkeypatch, tmp_path, 'seeking = ["summer"]\n')
    with pytest.raises(ValueError, match="allowed: internship, new_grad"):
        eligibility.load_preferences()
    use_prefs(monkeypatch, tmp_path, "seeking = 3\n")
    with pytest.raises(ValueError, match="seeking must be a list"):
        eligibility.load_preferences()


def test_template_documents_both_keys():
    text = (ROOT / "data" / "search-preferences.template.toml").read_text(encoding="utf-8")
    assert '# field = "industrial"' in text and '# seeking = ["internship", "new_grad"]' in text
    assert eligibility.load_preferences(eligibility.TEMPLATE_PREFERENCES_PATH).field_id == ""


# ------------------------------------------------------------ scoring ------


def test_general_rubric_is_valid_and_field_neutral():
    general = rubric_module.load_rubric(rubric_module.GENERAL_RUBRIC_PATH)
    assert general["components"]["founder_leverage"] == 0 and general["category_bonus"] == {}
    assert general["finance_hybrid_bonus"]["points"] == 0 and general["version"] != 8


@pytest.mark.parametrize(
    ("field_id", "title", "description"),
    [
        ("industrial", "Supply Chain Analyst", IE),
        ("finance", "Financial Analyst", FIN),
        ("mechanical", "Mechanical Design Engineer", ME),
    ],
)
def test_full_time_titles_are_scored_under_the_field_and_dropped_by_default(
    monkeypatch, tmp_path, field_id, title, description
):
    use_prefs(monkeypatch, tmp_path, f'field = "{field_id}"\nseeking = ["new_grad"]\n')
    under_field = score(title, description)
    assert not under_field["excluded"] and under_field["total"] > 40
    assert under_field["components"]["founder_leverage"] == 0
    assert under_field["components"]["finance_hybrid_bonus"] == 0
    if field_id != "mechanical":  # "engineer" is already a target word for the software search
        use_prefs(monkeypatch, tmp_path, None)
        assert score(title, description)["exclude_reason"] == "not_target_role"


@pytest.mark.parametrize(
    ("field_id", "title", "description"),
    [
        ("industrial", "Supply Chain Intern", IE),
        ("finance", "Summer 2027 Finance Intern", FIN),
        ("mechanical", "Mechanical Engineering Intern", ME),
    ],
)
def test_internships_pass_under_the_field_with_seeking_and_drop_by_default(
    monkeypatch, tmp_path, field_id, title, description
):
    use_prefs(monkeypatch, tmp_path, f'field = "{field_id}"\nseeking = ["internship"]\n')
    result = score(title, description)
    assert not result["excluded"] and result["total"] > 40
    # An internship is never penalised for seniority.
    assert result["components"]["seniority_fit"] == 50
    use_prefs(monkeypatch, tmp_path, None)
    assert score(title, description)["exclude_reason"] == "title_intern"
    use_prefs(monkeypatch, tmp_path, f'field = "{field_id}"\nseeking = ["new_grad"]\n')
    assert score(title, description)["exclude_reason"] == "title_intern"


def test_internship_only_drops_titles_without_an_intern_term(monkeypatch, tmp_path):
    use_prefs(monkeypatch, tmp_path, 'field = "industrial"\nseeking = ["internship"]\n')
    assert score("Supply Chain Analyst", IE)["exclude_reason"] == "not_internship"
    use_prefs(monkeypatch, tmp_path, 'field = "industrial"\nseeking = ["internship", "new_grad"]\n')
    assert not score("Supply Chain Analyst", IE)["excluded"]
    assert not score("Supply Chain Co-op", IE)["excluded"]


def test_seeking_alone_adjusts_the_shipped_rubric(monkeypatch, tmp_path):
    use_prefs(monkeypatch, tmp_path, 'seeking = ["internship", "new_grad"]\n')
    result = score("Software Engineering Intern", "Python FastAPI Postgres")
    assert not result["excluded"] and result["components"]["seniority_fit"] == 20
    assert rubric_module.load_rubric()["version"] == 8
    # the cached shipped rubric is never mutated
    assert rubric_module.load_rubric(rubric_module.DEFAULT_RUBRIC_PATH)["keywords"]["hard_filter_intern"]


def test_field_preset_skill_terms_drive_skill_match(monkeypatch, tmp_path):
    use_prefs(monkeypatch, tmp_path, 'field = "industrial"\n')
    rich = score("Supply Chain Analyst", IE)["components"]["skill_match"]
    bare = score("Supply Chain Analyst", "Answer phones.")["components"]["skill_match"]
    assert rich > bare >= 0


def test_a_summer_season_in_the_title_is_not_treated_as_a_past_date(monkeypatch, tmp_path):
    use_prefs(monkeypatch, tmp_path, 'field = "finance"\nseeking = ["internship"]\n')
    for title in ("Finance Intern - Summer 2027", "Summer 2027 Finance Intern", "Finance Intern, Summer 2028"):
        assert not score(title, FIN)["excluded"]


# ---------------------------------------------------------------- lane -----

BASE = SearchPreferences(
    version=1, allowed_countries=("US",), allow_us_remote=True, max_eligible_years=3,
    review_years_max=5, blocked_title_terms=("senior", "director"),
    review_title_terms=(), target_roles=("software engineer",), target_start="",
    required_application_fields=(),
)


@pytest.mark.parametrize(
    ("seeking", "title", "blocked"),
    [
        ((), "Supply Chain Intern", True),
        ((), "Supply Chain Analyst", False),
        (("new_grad",), "Supply Chain Co-op", True),
        (("internship",), "Supply Chain Intern", False),
        (("internship",), "Supply Chain Analyst", True),
        (("internship", "new_grad"), "Supply Chain Intern", False),
        (("internship", "new_grad"), "Supply Chain Analyst", False),
        (("internship", "new_grad"), "Senior Supply Chain Analyst", True),
    ],
)
def test_lane_title_gate_follows_seeking(seeking, title, blocked):
    assert finai_module._title_blocked(title, ("senior", "director"), seeking) is blocked


def test_lane_uses_the_preset_title_terms(monkeypatch, tmp_path):
    prefs = replace(BASE, field_id="industrial", seeking=("internship", "new_grad"),
                    target_roles=fields.get("industrial").target_roles)
    monkeypatch.setattr(finai_module.eligibility, "load_preferences", lambda: prefs)
    conn = db_module.connect(tmp_path / "lane.db")
    try:
        for i, title in enumerate(
            ["Supply Chain Intern", "Logistics Analyst", "Software Engineer", "Sales Representative"]
        ):
            conn.execute(
                """INSERT INTO postings (source, source_posting_id, company, title, location, url,
                       posted_at, raw_json, status, first_seen_at, last_seen_at)
                   VALUES ('ashby', ?, 'Acme', ?, 'New York, NY', 'https://x/' || ?, '2026-10-01',
                           '{}', 'active', '2026-10-01', '2026-10-01')""",
                (str(i), title, str(i)),
            )
        conn.commit()
        titles = {c["title"] for c in finai_module.candidates(conn)}
    finally:
        conn.close()
    assert titles == {"Supply Chain Intern", "Logistics Analyst"}


# --------------------------------------------------------------- feeds -----


def test_feeds_use_the_preset_when_field_is_set(monkeypatch, tmp_path):
    use_prefs(monkeypatch, tmp_path, "")
    assert fields.feed_search_queries(("a",)) == ("a",)
    assert fields.feed_muse_categories(("Software Engineering",)) == ("Software Engineering",)
    assert fields.feed_remotive_category("software-dev") == "software-dev"
    use_prefs(monkeypatch, tmp_path, 'field = "industrial"\nseeking = ["internship", "new_grad"]\n')
    queries = fields.feed_search_queries(("a",))
    assert "industrial engineer intern" in queries and "entry level industrial engineer" in queries
    assert fields.feed_muse_categories(("x",)) == fields.get("industrial").muse_categories
    assert fields.feed_remotive_category("software-dev") == "supply-chain"
    use_prefs(monkeypatch, tmp_path, 'field = "finance"\n')
    assert fields.feed_remotive_category("software-dev") == "finance"


def test_simplify_adds_the_internship_list_only_when_asked(monkeypatch, tmp_path):
    from jobhunt.sources import simplify

    use_prefs(monkeypatch, tmp_path, "")
    assert simplify._urls() == [simplify.URL]
    use_prefs(monkeypatch, tmp_path, 'seeking = ["internship", "new_grad"]\n')
    assert simplify._urls() == [simplify.URL, simplify.INTERN_URL]
    use_prefs(monkeypatch, tmp_path, 'seeking = ["internship"]\n')
    assert simplify._urls() == [simplify.INTERN_URL]


# ---------------------------------------------------------- seed file ------


def test_general_seed_is_shipped_and_used_when_field_is_set(monkeypatch, tmp_path):
    use_prefs(monkeypatch, tmp_path, "")
    assert seed.default_seed_path() == seed.DEFAULT_SEED_PATH
    use_prefs(monkeypatch, tmp_path, 'field = "industrial"\n')
    assert seed.default_seed_path() == seed.GENERAL_SEED_PATH
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert '"data/seed_companies.general.md" = "jobhunt/_bundled/data/seed_companies.general.md"' in pyproject


def test_general_seed_rows_are_real_verified_boards():
    rows, _ = seed.parse_seed_markdown(seed.GENERAL_SEED_PATH.read_text(encoding="utf-8"))
    assert len(rows) >= 100
    names = [r["name"] for r in rows]
    assert len(names) == len(set(names))
    for row in rows:
        assert row["platform"] in {"greenhouse", "lever", "ashby", "workday"}, row
        assert row["slug"] and row["verified"] == "yes", row
        if row["platform"] == "workday":
            assert row["slug"].count(":") == 2
    text = seed.GENERAL_SEED_PATH.read_text(encoding="utf-8")
    assert "Workday" in text and "never guessed" in text


# -------------------------------------------------- unset == today ---------

# Scores recorded from the code before `field` and `seeking` existed.
TODAY = [
    ("Software Engineer, New Grad",
     "Python FastAPI Postgres LLM agents. new grad. bachelor's in computer science or related field.",
     66, None),
    ("Forward Deployed Engineer", "customer-facing zero to one fintech payments, 2+ years", 59, None),
    ("Senior Staff Engineer", "python", 24, None),
    ("Machine Learning Engineer", "LLM pytest docker aws typescript 4+ years experience", 43, None),
    ("Account Executive", "sales", None, "not_target_role"),
    ("Software Engineering Intern", "python", None, "title_intern"),
    ("Supply Chain Analyst", "excel", None, "not_target_role"),
    ("Data Analyst", "python sql", None, "not_target_role"),
]


@pytest.mark.parametrize(("title", "description", "total", "reason"), TODAY)
def test_unset_field_reproduces_todays_scores(monkeypatch, tmp_path, title, description, total, reason):
    use_prefs(monkeypatch, tmp_path, None)
    result = score(title, description)
    assert result["total"] == total and result["exclude_reason"] == reason
    assert rubric_module.load_rubric() is rubric_module.load_rubric(rubric_module.DEFAULT_RUBRIC_PATH)


def test_local_rubric_still_wins_over_the_general_one(monkeypatch, tmp_path):
    use_prefs(monkeypatch, tmp_path, 'field = "industrial"\n')
    local = tmp_path / "rubric.local.json"
    data = json.loads(rubric_module.DEFAULT_RUBRIC_PATH.read_text(encoding="utf-8"))
    data.update(version=77, changelog={"77": "local"})
    local.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(rubric_module, "LOCAL_RUBRIC_PATH", local)
    assert rubric_module.load_rubric()["version"] == 77


# --- several fields at once ---------------------------------------------------------------------

CONSULT = "Excel PowerPoint stakeholder market research problem solving. Bachelor's degree."


def test_fields_list_loads_with_first_as_field_id_and_old_files_still_load(monkeypatch, tmp_path):
    use_prefs(monkeypatch, tmp_path, 'fields = ["industrial", "consulting", "data"]\n')
    prefs = eligibility.load_preferences()
    assert prefs.field_ids == ("industrial", "consulting", "data") and prefs.field_id == "industrial"
    use_prefs(monkeypatch, tmp_path, 'field = "finance"\n')
    prefs = eligibility.load_preferences()
    assert prefs.field_ids == ("finance",) and prefs.field_id == "finance"


def test_more_than_four_or_unknown_fields_fail_loudly(monkeypatch, tmp_path):
    use_prefs(monkeypatch, tmp_path, 'fields = ["industrial", "consulting", "data", "finance", "software"]\n')
    with pytest.raises(ValueError, match="at most 4"):
        eligibility.load_preferences()
    use_prefs(monkeypatch, tmp_path, 'fields = ["industrial", "nope"]\n')
    with pytest.raises(ValueError, match="unknown field"):
        eligibility.load_preferences()


def test_union_keeps_a_posting_that_matches_any_chosen_field(monkeypatch, tmp_path):
    title = "Strategy Intern"
    use_prefs(monkeypatch, tmp_path, 'fields = ["industrial"]\nseeking = ["internship"]\n')
    assert score(title, CONSULT)["excluded"]
    use_prefs(monkeypatch, tmp_path, 'fields = ["industrial", "consulting"]\nseeking = ["internship"]\n')
    both = score(title, CONSULT)
    assert not both["excluded"] and both["total"] > 40
    assert both["score_evidence"]["matched_field"] == "consulting"
    # A posting for the first field still matches, scored as that field.
    ind = score("Supply Chain Intern", IE)
    assert not ind["excluded"] and ind["score_evidence"]["matched_field"] == "industrial"
    # Same score as choosing that field alone: the best variant wins, nothing is averaged.
    use_prefs(monkeypatch, tmp_path, 'fields = ["consulting"]\nseeking = ["internship"]\n')
    assert score(title, CONSULT)["total"] == both["total"]


def test_union_keeps_the_graduation_year_filter(monkeypatch, tmp_path):
    use_prefs(monkeypatch, tmp_path, 'fields = ["industrial", "consulting"]\nseeking = ["internship"]\n')
    rubric = {**rubric_module.load_rubric(), "grad_window": {"year": 2027, "month": 5, "degree_level": "bachelor"}}
    wrong_year = posting("Strategy Intern", CONSULT + " Open to students graduating in December 2029.")
    assert scoring.score_posting(wrong_year, rubric, None)["excluded"]


def test_union_feeds_use_every_chosen_field(monkeypatch, tmp_path):
    use_prefs(monkeypatch, tmp_path, 'fields = ["industrial", "consulting"]\nseeking = ["internship"]\n')
    queries = fields.feed_search_queries(("default",))
    assert any("supply chain" in q.lower() for q in queries)
    assert any("consult" in q.lower() or "strategy" in q.lower() for q in queries)
    assert fields.feed_remotive_categories("software-dev") == ["supply-chain", "strategy"]
