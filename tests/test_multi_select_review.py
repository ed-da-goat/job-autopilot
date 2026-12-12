# ruff: noqa: F811
"""Re-review fixes for menu capture and the short-label exemption: a menu that repeats an option
text is unreadable, capture never disturbs a value or presses Escape on a menu that is shut or
runs on a page without the submit guard, and a legal or test-score label that is about someone
else is never offered to the student."""

from __future__ import annotations

import pytest

from jobhunt.apply_assist import fill, provenance, solve
from jobhunt.apply_assist import questions as qa
from tests.test_click_invariant import RESUME, _prefs
from tests.test_fill_browser import browser, fast_waits, page  # noqa: F401  # fixtures
from tests.test_multi_select import (
    _SIM,
    CITIES,
    CITY_OPTIONS,
    FORM,
    HEAD,
    IDS,
    _chips,
    _lane,
    _load,
    _spec,
)


@pytest.mark.parametrize("repeated", [
    ["New York", "Remote", "New York"],
    ["New York", "Remote", " new  york "],
])
def test_a_menu_that_repeats_an_option_text_is_unreadable_so_the_field_parks(page, fast_waits, repeated, monkeypatch):
    _prefs(monkeypatch)
    _load(page, city_options=repeated)
    fields = fill.scan_fields(page, autoapply=True)
    spec = _spec(fields, CITIES)
    assert spec.menu_options == [] and spec.multi is True
    answers = _lane(CITIES, ["Remote"], options=["New York", "Remote"])
    res = solve.resolve(fields, answers, RESUME, None, "Acme", autoapply=True)
    mine = [r for r in provenance.annotate(res, answers, RESUME) if r.field.label.startswith(CITIES[:HEAD])]
    assert [r.action for r in mine] == ["ask"]


@pytest.mark.parametrize("label", [
    "Spouse citizenship", "Parent's citizenship", "Reference citizenship",
    "Emergency contact citizenship", "Citizenship (dependent)", "Spouse nationality",
    "Mother's SAT score", "Sibling ACT score", "Sponsor name",
])
def test_a_short_label_about_another_person_or_another_noun_is_never_offered(label):
    assert qa.job_refusal(label)
    blocker = f"required field needs a human: {label} (unrecognized field)"
    assert qa.job_question_from_blocker(blocker) is None


@pytest.mark.parametrize("label", ["Citizenship Status", "SAT Score", "ACT Composite Score", "Citizenship"])
def test_the_applicants_own_short_legal_and_score_labels_are_still_offered(label):
    assert qa.job_refusal(label) == ""


def test_escape_is_sent_only_to_a_menu_that_opened(page, fast_waits, monkeypatch):
    monkeypatch.setattr("jobhunt.apply_assist.menu_capture._POLLS", 2)
    from jobhunt.apply_assist import submit_guard

    submit_guard.install(page)
    page.set_content(FORM.read_text())
    page.evaluate("""(id) => { window.__keys = [];
      document.getElementById(id).addEventListener('keydown', (e) => window.__keys.push(e.key)); }""", IDS[CITIES])
    spec = _spec(fill.scan_fields(page, autoapply=True), CITIES)  # a box whose menu never opens
    assert spec.menu_options == [] and page.evaluate("window.__keys") == ["ArrowDown"]


def test_a_capture_that_changes_the_committed_value_records_nothing_and_parks_the_field(page, fast_waits, monkeypatch):
    # A react-select whose Escape clears a pre-filled value: reading its menu would erase it.
    _prefs(monkeypatch)
    _load(page, cities=["Austin"])
    page.evaluate("""(id) => document.getElementById(id).addEventListener('keydown',
      (e) => { if (e.key === 'Escape') window.__clear[id](); })""", IDS[CITIES])
    fields = fill.scan_fields(page, autoapply=True)
    spec = _spec(fields, CITIES)
    assert spec.disturbed is True and spec.menu_options == []
    assert _chips(page) == []  # the page did lose the chip: nothing about this field is trusted
    answers = _lane(CITIES, ["Atlanta"], options=CITY_OPTIONS)
    res = solve.resolve(fields, answers, RESUME, None, "Acme", autoapply=True)
    assert [r.action for r in res if r.field.label.startswith(CITIES[:HEAD])] == ["ask"]


def test_capture_never_runs_on_a_page_without_the_submit_guard(page, fast_waits):
    _load(page, guard=False)
    fields = fill.scan_fields(page, autoapply=True)
    assert all(not f.menu_options and not f.multi for f in fields)
    assert page.evaluate("window.__keys") == [] and page.evaluate("window.__menus") == 0
    assert _SIM  # the page was brought to life; capture simply never touched it
