"""Education and timing fields on real Greenhouse forms: degree, graduation date, GPA,
internship start, highest level completed. Made-up student (Sam Rivera). Honesty edges:
a GPA is never rounded up, a master's field never gets the bachelor's date, and every
graduation field is asked when no graduation date is known. Pure: no browser."""

from __future__ import annotations

from datetime import date

import pytest

from jobhunt import eligibility
from jobhunt.apply_assist import solve
from jobhunt.apply_assist.schema import FieldSpec

ANSWERS = {"degree": "B.S.", "gpa": "3.75", "first_name": "Sam", "last_name": "Rivera"}


def _field(label, kind="select", options=None, required=True):
    return FieldSpec(
        selector="#f", kind=kind, label=label, required=required, options=list(options or [])
    )


def _standing(monkeypatch, **kw):
    kw.setdefault("degree_level", "bachelor")
    monkeypatch.setattr(solve, "_standing", lambda: eligibility.StandingAnswers(**kw))


def _one(field, answers=None):
    (res,) = solve.resolve(
        [field], ANSWERS if answers is None else answers, "/x.pdf", None, None,
        autoapply=True,
    )  # fmt: skip
    return res


@pytest.fixture
def grad_2029(monkeypatch):
    _standing(monkeypatch, graduation="2029-05", earliest_start=date(2027, 5, 10))


# --- Degree ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("options", "expected"),
    [
        (["Associate's", "Bachelor's Degree", "Master's Degree"], "Bachelor's Degree"),
        (["Bachelors", "Masters", "PhD"], "Bachelors"),
        (["Bachelor of Arts", "Bachelor of Science", "Master of Science"], "Bachelor of Science"),
        (["BA", "BS", "MS"], "BS"),
        (["Bachelor of Arts", "Bachelor's Degree"], "Bachelor's Degree"),
    ],
)
def test_a_stored_bs_takes_the_menus_own_spelling(options, expected):
    res = _one(_field("Degree*", "select", options))
    assert (res.action, res.value) == ("fill", expected)


def test_a_stored_degree_line_takes_its_kind_from_the_opening():
    line = "B.S. Industrial Engineering, Example Tech, May 2029"
    menu = ["Bachelor of Arts", "Bachelor of Science"]
    assert solve.pick_option("degree_bachelor", [line], menu) == "Bachelor of Science"


def test_a_stored_bs_never_takes_the_arts_degree():
    res = _one(_field("Degree*", "select", ["Bachelor of Arts", "Bachelor of Fine Arts"]))
    assert res.action == "ask"


def test_a_degree_menu_naming_two_bachelor_spellings_of_one_tier_is_asked():
    assert solve.pick_option("degree_bachelor", ["B.S."], ["BS", "B.S."]) is None


def test_a_react_select_degree_gets_the_rule_not_a_guess():
    res = _one(_field("Degree*", "text"))
    assert (res.action, res.option_rule) == ("fill", "degree_bachelor")
    menu = ["Associate", "Bachelor of Science", "Bachelor of Arts"]
    assert solve.pick_option(res.option_rule, res.option_args, menu) == "Bachelor of Science"


# --- Education end date (expected graduation) -------------------------------------------


def test_the_education_end_date_is_the_setup_graduation(monkeypatch):
    _standing(monkeypatch, graduation="2029-05")
    fields = [_field("School*", "text"), _field("End date month*", "text"), _field("End date year*", "text")]
    got = solve.resolve(fields, ANSWERS, "/x.pdf", None, None, autoapply=True)
    assert [(r.action, r.value) for r in got[1:]] == [("fill", "May"), ("fill", "2029")]


def test_the_education_end_date_is_asked_when_no_graduation_is_known(monkeypatch):
    _standing(monkeypatch, graduation="")
    fields = [_field("School*", "text"), _field("End date year*", "text")]
    got = solve.resolve(fields, ANSWERS, "/x.pdf", None, None, autoapply=True)
    assert got[1].action == "ask"


# --- Anticipated graduation date menus --------------------------------------------------

BACHELOR = "Select your anticipated bachelor's degree graduation date*"
MASTER = "Select your anticipated master's degree graduation date*"


@pytest.mark.parametrize(
    ("options", "expected"),
    [
        (["12/2028", "05/2029", "12/2029"], "05/2029"),
        (["5/2029", "6/2029"], "5/2029"),
        (["May 2029", "December 2029"], "May 2029"),
        (["2029-05", "2029-12"], "2029-05"),
    ],
)
def test_the_bachelor_graduation_menu_takes_the_stored_month(grad_2029, options, expected):
    res = _one(_field(BACHELOR, "select", options))
    assert (res.action, res.value) == ("fill", expected)


def test_the_bachelor_graduation_menu_without_the_month_is_asked(grad_2029):
    assert _one(_field(BACHELOR, "select", ["12/2028", "12/2029"])).action == "ask"


def test_graduation_fields_are_asked_when_no_graduation_is_known(monkeypatch):
    _standing(monkeypatch, graduation="")
    assert _one(_field(BACHELOR, "select", ["05/2029"])).action == "ask"


def test_a_masters_date_menu_is_not_applicable_never_the_bachelor_date(grad_2029):
    res = _one(_field(MASTER, "select", ["Not Applicable", "05/2029", "12/2029"]))
    assert (res.action, res.value) == ("fill", "Not Applicable")
    # no such option: asked, and the bachelor's 05/2029 is NOT taken instead
    res = _one(_field(MASTER, "select", ["05/2029", "12/2029"]))
    assert res.action == "ask"


def test_a_masters_date_menu_is_asked_when_the_degree_level_is_unknown(monkeypatch):
    _standing(monkeypatch, graduation="2029-05", degree_level="")
    res = _one(_field(MASTER, "select", ["Not Applicable", "05/2029"]), {"first_name": "Sam"})
    assert res.action == "ask"


# --- GPA ---------------------------------------------------------------------------------

GPA_MENU = ["3.9 out of 4.0", "3.8 out of 4.0", "3.7 out of 4.0", "3.6 out of 4.0"]


def test_the_undergrad_gpa_is_floored_never_rounded_up(grad_2029):
    label = "Undergrad GPA: Please convert your GPA to a 4.0 scale."
    res = _one(_field(label, "select", GPA_MENU))
    assert (res.action, res.value) == ("fill", "3.7 out of 4.0")


def test_a_gpa_menu_with_nothing_at_or_below_is_asked(grad_2029):
    res = _one(_field("GPA (Undergraduate)", "select", ["3.9 out of 4.0", "3.8 out of 4.0"]))
    assert res.action == "ask"


def test_an_exact_gpa_option_is_taken(grad_2029):
    res = _one(_field("GPA (Undergraduate)", "select", ["3.8 out of 4.0", "3.75 out of 4.0"]))
    assert res.value == "3.75 out of 4.0"


def test_a_gpa_menu_on_another_scale_is_asked(grad_2029):
    res = _one(_field("GPA (Undergraduate)", "select", ["4.5 out of 5.0", "3.5 out of 5.0"]))
    assert res.action == "ask"


@pytest.mark.parametrize("label", ["Masters GPA", "Doctorate GPA"])
def test_a_graduate_gpa_is_not_applicable_when_the_menu_has_it(grad_2029, label):
    res = _one(_field(label, "select", ["Not Applicable", "3.8 out of 4.0"]))
    assert (res.action, res.value) == ("fill", "Not Applicable")
    assert _one(_field(label, "select", ["3.8 out of 4.0", "3.7 out of 4.0"])).action == "ask"


def test_the_gpa_read_off_the_degree_line_is_floored_too(grad_2029):
    answers = {"degree": "B.S. Industrial Engineering GPA 3.75"}
    res = _one(_field("Undergrad GPA (4.0 scale)", "select", GPA_MENU), answers)
    assert res.value == "3.7 out of 4.0"


# --- Internship start date ---------------------------------------------------------------

TERMS = [
    "Monday, May 10, 2027- July 30, 2027",
    "Monday, May 17, 2027- August 6, 2027",
    "Monday, June 14, 2027- August 27, 2027",
]
START = "Preferred Internship/Co-Op Start Date"


def test_the_internship_term_is_the_earliest_on_or_after_the_earliest_start(monkeypatch):
    _standing(monkeypatch, earliest_start=date(2027, 5, 11))
    assert _one(_field(START, "select", TERMS)).value == TERMS[1]
    _standing(monkeypatch, earliest_start=date(2027, 5, 10))
    assert _one(_field(START, "select", TERMS)).value == TERMS[0]


def test_the_internship_term_must_end_by_the_latest_end_when_one_is_known(monkeypatch):
    _standing(monkeypatch, earliest_start=date(2027, 5, 10), latest_end=date(2027, 8, 1))
    assert _one(_field(START, "select", TERMS[1:])).action == "ask"  # Aug 6 and later
    assert _one(_field(START, "select", TERMS[:1] + TERMS[2:])).value == TERMS[0]


def test_no_internship_term_after_the_earliest_start_is_asked(monkeypatch):
    _standing(monkeypatch, earliest_start=date(2027, 9, 1))
    assert _one(_field(START, "select", TERMS)).action == "ask"


def test_no_earliest_start_leaves_the_internship_term_asked(monkeypatch):
    _standing(monkeypatch)
    assert _one(_field(START, "select", TERMS)).action == "ask"


def test_the_latest_end_is_loaded_from_the_standing_table():
    table = {"earliest_start": "2027-05-10", "latest_end": "2027-08-15"}
    assert eligibility.load_standing_answers(table).latest_end == date(2027, 8, 15)
    assert eligibility.load_standing_answers({"latest_end": "soon"}).latest_end is None


# --- Highest level of education completed -------------------------------------------------

HIGHEST = "What is your highest level of education completed?"
LEVELS = ["High School Diploma/GED", "Bachelors Degree", "Masters Degree"]


def test_a_current_undergrad_is_asked_the_highest_level_completed(grad_2029):
    assert _one(_field(HIGHEST, "select", LEVELS)).action == "ask"


def test_a_graduate_takes_the_bachelors_as_highest_completed(monkeypatch):
    _standing(monkeypatch, graduation="2020-05")
    res = _one(_field(HIGHEST, "select", LEVELS))
    assert (res.action, res.value) == ("fill", "Bachelors Degree")


def test_the_highest_level_is_asked_when_no_graduation_is_known(monkeypatch):
    _standing(monkeypatch, graduation="")
    assert _one(_field(HIGHEST, "select", LEVELS)).action == "ask"


# --- What real Greenhouse forms showed (2026-12-11, react-selects scan as text boxes) ------


def test_a_degree_menu_spelling_the_bachelors_twice_takes_the_degree_spelling():
    menu = ["Associates", "Bachelors", "Bachelor's Degree", "Masters", "Master's Degree"]
    assert solve.pick_option("degree_bachelor", ["B.S."], menu) == "Bachelor's Degree"


def test_the_gpa_floor_ignores_a_second_five_point_list_in_the_menu():
    menu = ["3.8 out of 4.0", "3.7 out of 4.0", "Below 3.0 out of 4.0", "--------------",
            "3.8 out of 5.0", "3.75 out of 5.0"]  # fmt: skip
    assert solve.pick_option("gpa_floor", ["3.75"], menu) == "3.7 out of 4.0"
    assert solve.pick_option("gpa_floor", ["3.75"], ["4.5 out of 5.0", "3.5 out of 5.0"]) is None


def test_a_react_select_gpa_carries_the_floor_rule_and_a_plain_box_keeps_the_number(grad_2029):
    label = "Undergrad GPA: Please convert your GPA to a 4.0 scale. *"
    res = _one(_field(label, "text"))
    assert (res.action, res.value, res.option_rule, res.option_args) == (
        "fill", "3.75", "gpa_floor", ["3.75"],
    )  # fmt: skip
    assert "gpa_floor" not in solve.MENU_ONLY_RULES  # a plain GPA box is still typed


def test_a_react_select_graduate_gpa_is_a_menu_only_not_applicable(grad_2029):
    res = _one(_field("Masters GPA: Please convert your GPA to a 4.0 scale.", "text"))
    assert (res.action, res.option_rule) == ("fill", "not_applicable")
    assert res.option_rule in solve.MENU_ONLY_RULES  # never typed into a plain box


def test_a_react_select_internship_start_carries_the_rule(monkeypatch):
    _standing(monkeypatch, earliest_start=date(2027, 5, 10))
    res = _one(_field(START, "text"))
    assert (res.action, res.option_rule, res.option_args) == (
        "fill", "internship_start", ["2027-05-10", ""],
    )  # fmt: skip
    assert solve.pick_option(res.option_rule, res.option_args, TERMS) == TERMS[0]
    # a stored start_date (ISO) is what a plain box is typed, but the menu is read by rule
    stored = _one(_field(START, "text"), {**ANSWERS, "start_date": "2027-05-10"})
    assert (stored.value, stored.option_rule) == ("2027-05-10", "internship_start")


def test_a_react_select_graduation_date_with_a_menu_that_stops_early_has_no_option(grad_2029):
    res = _one(_field(BACHELOR, "text"))
    assert (res.option_rule, res.option_args) == ("grad_month_year", ["2029", "5"])
    menu = ["11/2028", "12/2028", "Not Listed"]
    assert solve.pick_option(res.option_rule, res.option_args, menu) is None
    assert solve.pick_option("not_applicable", [], menu) is None  # "Not Listed" is not N/A


def test_education_year_number_boxes_take_the_graduation_year(grad_2029):
    fields = [_field("School*", "text"), _field("End date year*", "number")]
    got = solve.resolve(fields, ANSWERS, "/x.pdf", None, None, autoapply=True)
    assert (got[1].action, got[1].value) == ("fill", "2029")
    other = solve.resolve([_field("Years of experience", "number")], ANSWERS, "/x.pdf",
                          None, None, autoapply=True)  # fmt: skip
    assert other[0].action == "ask"


def test_the_new_answers_have_a_source_the_submit_gate_accepts(grad_2029):
    from jobhunt.apply_assist import provenance

    fields = [
        _field(BACHELOR, "select", ["05/2029"]),
        _field(MASTER, "select", ["Not Applicable"]),
        _field("Masters GPA", "select", ["Not Applicable", "3.8 out of 4.0"]),
        _field("Undergrad GPA", "select", GPA_MENU),
        _field(START, "select", TERMS),
    ]
    got = provenance.annotate(
        solve.resolve(fields, ANSWERS, "/x.pdf", None, None, autoapply=True), ANSWERS, None
    )
    assert [r.source for r in got] == ["derived", "standing", "standing", "stored", "standing"]
    assert all(r.action == "fill" for r in got)
