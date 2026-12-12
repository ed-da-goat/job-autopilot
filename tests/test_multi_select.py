# ruff: noqa: F811
"""React-select menus (single and multi) are read like a user sees them, and a student's own
per-job list answer for a multi-select is filled exactly, read back chip by chip, and parked on
any difference. Browser tests load a real saved Greenhouse form (tests/fixtures/forms) and bring
its react-selects to life with a small script, since a saved page has no menus."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from jobhunt import autopilot_state, db
from jobhunt.apply_assist import fill, job_answers, menu_capture, provenance, solve, submit, submit_guard
from jobhunt.apply_assist import questions as qa
from jobhunt.apply_assist.schema import FieldSpec, Resolution, TriageDigest
from tests.test_autopilot_api import http  # noqa: F401  # the fixture
from tests.test_click_invariant import EMPTY, RESUME, _prefs, click_pass
from tests.test_job_answer_gate import _park_with_options
from tests.test_fill_browser import browser, fast_waits, page  # noqa: F401  # fixtures

FORM = Path(__file__).parent / "fixtures" / "forms" / "dev" / "greenhouse-datadog-8226352.html"
CITIES = "In what cities are you available to work?"
CITY_OPTIONS = ["Atlanta", "Austin", "New York", "None of the above"]
LANGS = "Please select all the languages you speak fluently."
LANG_OPTIONS = ["English", "French", "German"]
AUTH = "Are you legally authorised to work full-time in the country where this job is based?"
AUTH_OPTIONS = ["No", "No, but I will be in the future", "Yes"]
IDS = {CITIES: "question_69392465[]", LANGS: "question_69392466[]", AUTH: "question_69392464"}
HEAD = 30  # a label's first characters: the saved form's own labels end with a required mark

# Brings the saved form's react-selects to life: ArrowDown opens the menu, typing filters it,
# Tab commits the focused option, Escape closes, a multi-select shows chips and hides what is
# picked. Options are not in a saved page, so the test supplies them by input id.
_SIM = r"""
(cfg) => {
  window.__keys = [];
  window.__menus = 0;
  for (const [id, spec] of Object.entries(cfg)) {
    const input = document.getElementById(id);
    if (!input) continue;
    const control = input.closest('[class*="select__control"]');
    const box = control.querySelector('[class*="value-container"]');
    const multi = box.className.includes('is-multi');
    let open = false, query = '', focused = 0, shown = [];
    const chosen = (spec.chosen || []).slice();
    const draw = () => {
      box.querySelectorAll('.sim-chip').forEach((n) => n.remove());
      chosen.forEach((text) => {
        const chip = document.createElement('div');
        chip.className = multi ? 'select__multi-value sim-chip' : 'select__single-value sim-chip';
        if (multi) {
          const label = document.createElement('div');
          label.className = 'select__multi-value__label';
          label.textContent = text;
          chip.appendChild(label);
        } else chip.textContent = text;
        box.insertBefore(chip, box.firstChild);
      });
      const old = document.getElementById('sim-menu-' + id);
      if (old) old.remove();
      input.setAttribute('aria-expanded', open ? 'true' : 'false');
      input.removeAttribute('aria-activedescendant');
      if (!open) return;
      const menu = document.createElement('div');
      menu.id = 'sim-menu-' + id;
      menu.className = 'select__menu';
      const list = document.createElement('div');
      list.className = 'select__menu-list';
      list.setAttribute('role', 'listbox');
      shown.forEach((text, i) => {
        const opt = document.createElement('div');
        opt.id = 'sim-opt-' + id + '-' + i;
        opt.setAttribute('role', 'option');
        opt.className = 'select__option' + (i === focused ? ' select__option--is-focused' : '');
        opt.textContent = text;
        list.appendChild(opt);
      });
      menu.appendChild(list);
      control.parentElement.appendChild(menu);
      if (shown.length) input.setAttribute('aria-activedescendant', 'sim-opt-' + id + '-' + focused);
    };
    const refilter = () => {
      shown = spec.options.filter((t) => (!multi || !chosen.includes(t)) &&
        (!query || t.toLowerCase().includes(query.toLowerCase())));
      focused = 0;
    };
    input.addEventListener('input', () => { query = input.value; open = true; refilter(); draw(); });
    input.addEventListener('keydown', (ev) => {
      window.__keys.push(ev.key);
      if (ev.key === 'ArrowDown') {
        ev.preventDefault();
        if (!open) { open = true; refilter(); window.__menus += 1; }
        else if (shown.length) focused = (focused + 1) % shown.length;
        draw();
      } else if (ev.key === 'Tab' && open && shown.length) {
        ev.preventDefault();
        const text = shown[focused];
        if (multi) chosen.push(text); else { chosen.length = 0; chosen.push(text); }
        open = false; query = ''; input.value = '';
        draw();
      } else if (ev.key === 'Escape') {
        open = false; query = ''; input.value = ''; draw();
      }
    });
    input.addEventListener('blur', () => { query = ''; input.value = ''; open = false; draw(); });
    draw();
    window.__pick = window.__pick || {};
    window.__pick[id] = (text) => { chosen.push(text); draw(); };
    window.__clear = window.__clear || {};
    window.__clear[id] = () => { chosen.length = 0; draw(); };
  }
}
"""


def _load(page, city_options=None, guard=True, **chosen):
    if guard:
        submit_guard.install(page)  # every run page has the dry-run guard before its first load
    page.set_content(FORM.read_text())
    cfg = {
        IDS[CITIES]: {"options": city_options or CITY_OPTIONS, "chosen": chosen.get("cities", [])},
        IDS[LANGS]: {"options": LANG_OPTIONS},
        IDS[AUTH]: {"options": AUTH_OPTIONS},
    }
    page.evaluate(_SIM, cfg)


def _chips(page, label=CITIES):
    return page.evaluate(
        "(id) => Array.from(document.getElementById(id).closest('[class*=\"select__control\"]')"
        ".querySelectorAll('.select__multi-value__label')).map((n) => n.textContent)",
        IDS[label],
    )


def _spec(fields, label):
    return next(f for f in fields if f.label.startswith(label[:HEAD]))


def _lane(label, picked, pid=5, options=None):
    value = job_answers.encode_multi(picked) if isinstance(picked, list) else picked
    job = {qa.job_key(pid, label): value}
    opts = {qa.job_key(pid, label): options} if options is not None else None
    return provenance.lane_answers(dict(EMPTY), {}, job=job, posting_id=pid, job_options=opts)


def _multi_field(options=CITY_OPTIONS):
    return FieldSpec(selector="#c", kind="text", label=CITIES, required=True, multi=True,
                     menu_options=list(options))


def _passed(answers, field=None):
    _, passed = click_pass([field or _multi_field()], answers)
    return [(r.value, r.source) for r in passed]


# --- the encoding -------------------------------------------------------------------------


def test_a_multi_select_answer_round_trips_through_one_encoding():
    picked = ["Atlanta, GA", 'The "Big" Apple', "Zürich", "None of the above"]
    text = job_answers.encode_multi(picked)
    assert isinstance(text, str) and job_answers.decode_multi(text) == picked
    assert job_answers.decode_multi(job_answers.encode_multi(["  New   York "])) == ["New York"]
    for bad in ("", "Atlanta", "[]", "[1]", '["a", ""]', '{"a": 1}', "[not json", None, 7):
        assert job_answers.decode_multi(bad) is None


def test_a_multi_select_answer_is_checked_against_the_forms_options_and_stored_as_a_job_answer(tmp_path):
    q = {"options": CITY_OPTIONS, "multi": True, "kind": "choice"}
    text = job_answers.check_value(q, ["Atlanta", "Austin"])
    assert job_answers.decode_multi(text) == ["Atlanta", "Austin"]
    assert job_answers.check_value(q, text) == text
    for bad in ([], ["Atlanta", "Atlanta"], ["Atlanta, GA"], ["atlanta"], "Atlanta"):
        with pytest.raises(ValueError):
            job_answers.check_value(q, bad)
    agree = {"options": ["I agree to the terms", "No"], "multi": True}
    with pytest.raises(ValueError):
        job_answers.check_value(agree, ["I agree to the terms"])
    from jobhunt import db

    conn = db.connect(tmp_path / "a.db")
    job_answers.set_answer(conn, 5, CITIES, text, CITY_OPTIONS)
    assert job_answers.get_for_posting(conn, 5) == {qa.job_key(5, CITIES): text}
    assert job_answers.get_options_for_posting(conn, 5) == {qa.job_key(5, CITIES): CITY_OPTIONS}


def test_a_recorded_multi_select_is_a_question_the_student_may_answer_for_the_job():
    item = {"blockers": [f"required field needs a human: {CITIES} (unrecognized field)"],
            "options": {qa.norm_label(CITIES): CITY_OPTIONS}, "multi": [qa.norm_label(CITIES)]}
    [q] = qa.job_questions_of(item)
    assert (q["options"], q["multi"], q["kind"]) == (CITY_OPTIONS, True, "choice")
    # the same label with no recorded multi flag is not offered (nothing says it takes several)
    assert qa.job_questions_of({**item, "multi": []}) == []


# --- resolving and the gate ---------------------------------------------------------------


def test_the_students_list_resolves_to_exactly_those_options_and_stands_behind_the_click(monkeypatch):
    _prefs(monkeypatch)
    answers = _lane(CITIES, ["Austin", "Atlanta"], options=CITY_OPTIONS)
    [(value, source)] = _passed(answers)
    assert job_answers.decode_multi(value) == ["Austin", "Atlanta"] and source == "stored"


@pytest.mark.parametrize(
    "picked",
    [["Atlanta, GA"], ["atlanta", "Zurich"], ["Atlanta", "Atlanta"], []],
    ids=["near-match", "one-unknown", "duplicate", "empty"],
)
def test_a_near_match_unknown_duplicate_or_empty_list_parks(monkeypatch, picked):
    _prefs(monkeypatch)
    value = picked if picked else "[]"
    assert _passed(_lane(CITIES, value, options=CITY_OPTIONS)) == []
    assert _passed(_lane(CITIES, value)) == []


def test_none_of_the_above_is_sent_only_when_the_student_picked_it(monkeypatch):
    _prefs(monkeypatch)
    [(value, _)] = _passed(_lane(CITIES, ["Atlanta"], options=CITY_OPTIONS))
    assert job_answers.decode_multi(value) == ["Atlanta"]
    [(value, _)] = _passed(_lane(CITIES, ["None of the above"], options=CITY_OPTIONS))
    assert job_answers.decode_multi(value) == ["None of the above"]


def test_no_rule_stored_or_derived_answer_picks_options_for_a_multi_select(monkeypatch):
    _prefs(monkeypatch)
    for answers in (dict(EMPTY), {**EMPTY, "work_authorization": "Yes", "sponsorship": "No"}):
        resolutions, passed = click_pass([_multi_field()], answers)
        assert passed == [] and [r.action for r in resolutions] == ["ask"]
    # another posting's list never reaches this one
    other = _lane(CITIES, ["Atlanta"], pid=9, options=CITY_OPTIONS)
    other.posting_id = 5
    assert _passed(other) == []


def test_an_option_set_changed_since_the_student_answered_parks(monkeypatch):
    _prefs(monkeypatch)
    assert _passed(_lane(CITIES, ["Atlanta"], options=CITY_OPTIONS)) != []
    assert _passed(_lane(CITIES, ["Atlanta"], options=[*CITY_OPTIONS, "Denver"])) == []
    assert _passed(_lane(CITIES, ["Atlanta"], options=CITY_OPTIONS[:-1])) == []


# --- capture and fill in a real browser ---------------------------------------------------


def test_the_scan_reads_every_menu_on_a_real_form_without_changing_a_value(page, fast_waits):
    _load(page)
    fields = fill.scan_fields(page, autoapply=True)
    cities, langs, auth = (_spec(fields, x) for x in (CITIES, LANGS, AUTH))
    assert (cities.multi, cities.menu_options) == (True, CITY_OPTIONS)
    assert (langs.multi, langs.menu_options) == (True, LANG_OPTIONS)
    assert (auth.multi, auth.menu_options) == (False, AUTH_OPTIONS)
    # the three react-selects the page brought to life were opened; no other field has options
    assert page.evaluate("window.__menus") == 3
    assert {f.label[:HEAD] for f in fields if f.menu_options} == {x[:HEAD] for x in (CITIES, LANGS, AUTH)}
    # nothing typed, nothing picked, every menu closed, only ArrowDown and Escape sent
    assert set(page.evaluate("window.__keys")) == {"ArrowDown", "Escape"}
    assert _chips(page) == [] and _chips(page, LANGS) == []
    assert page.evaluate("document.querySelectorAll('.select__menu').length") == 0
    assert page.evaluate("document.querySelectorAll('.sim-chip').length") == 0


def test_a_menu_that_does_not_open_records_no_options(page, fast_waits, monkeypatch):
    monkeypatch.setattr(menu_capture, "_POLLS", 2)
    submit_guard.install(page)
    page.set_content(FORM.read_text())
    page.evaluate(_SIM, {IDS[CITIES]: {"options": []}})
    spec = _spec(fill.scan_fields(page, autoapply=True), CITIES)
    assert spec.menu_options == [] and spec.multi is True


def _resolved(page, label, value, options):
    fields = fill.scan_fields(page, autoapply=True)
    answers = _lane(label, value, options=options)
    res = solve.resolve(fields, answers, RESUME, None, "Acme", autoapply=True)
    res = provenance.annotate(res, answers, RESUME)
    return [r for r in res if r.field.label.startswith(label[:HEAD])]


def test_the_fill_picks_exactly_the_students_set_and_reads_the_chips_back(page, fast_waits, monkeypatch):
    _prefs(monkeypatch)
    _load(page)
    mine = _resolved(page, CITIES, ["New York", "Atlanta"], CITY_OPTIONS)
    assert [(r.action, r.source) for r in mine] == [("fill", "stored")]
    outcomes = fill.apply_resolutions(page, mine, autoapply=True)
    assert [(o.committed, o.error) for o in outcomes] == [(True, "")]
    assert sorted(_chips(page)) == ["Atlanta", "New York"]
    assert sorted(job_answers.decode_multi(outcomes[0].readback)) == ["Atlanta", "New York"]


def test_an_extra_committed_chip_parks_the_field(page, fast_waits, monkeypatch):
    _prefs(monkeypatch)
    _load(page)
    mine = _resolved(page, CITIES, ["Atlanta"], CITY_OPTIONS)
    page.evaluate("(id) => window.__pick[id]('Austin')", IDS[CITIES])  # a chip the page added itself
    [outcome] = fill.apply_resolutions(page, mine, autoapply=True)
    assert outcome.committed is False and outcome.error
    assert sorted(_chips(page)) == ["Atlanta", "Austin"]
    digest = TriageDigest(5, "u", "greenhouse", [outcome], [], [], [])
    assert any("did not take the answer" in b for b in submit._honesty_blockers(digest))


def test_a_chip_already_on_the_form_changes_the_menu_and_no_answer_stands_behind_the_fill(page, fast_waits, monkeypatch):
    _prefs(monkeypatch)
    _load(page, cities=["Austin"])
    [mine] = _resolved(page, CITIES, ["Atlanta"], CITY_OPTIONS)
    assert mine.source == ""  # click mode parks a value with no source (park_unsourced)
    [parked] = provenance.park_unsourced([mine])
    assert parked.action == "ask" and parked.value is None


def test_a_near_match_value_is_never_committed_whatever_the_menu_offers(page, fast_waits):
    _load(page)
    spec = _spec(fill.scan_fields(page, autoapply=True), CITIES)
    for wrong in (["Atlant"], ["atlanta, ga"], ["Atlanta", "Boston"]):
        res = Resolution(spec, qa.job_key(5, CITIES), "fill", value=job_answers.encode_multi(wrong))
        [outcome] = fill.apply_resolutions(page, [res], autoapply=True)
        assert outcome.committed is False and outcome.error
        assert "Atlant" not in _chips(page) and "Boston" not in _chips(page)


def test_a_single_menu_answer_is_one_exact_option_from_the_captured_list(page, fast_waits, monkeypatch):
    _prefs(monkeypatch)
    _load(page)
    [mine] = _resolved(page, AUTH, "No", AUTH_OPTIONS)
    assert (mine.action, mine.value, mine.source) == ("fill", "No", "stored")
    [outcome] = fill.apply_resolutions(page, [mine], autoapply=True)
    assert outcome.committed and outcome.readback == "No"
    # his words are one option exactly: the start of a longer option is not a pick
    [mine] = _resolved(page, AUTH, "No, but I will", AUTH_OPTIONS)
    assert mine.action == "ask"


def test_options_of_lists_a_captured_menu_and_the_multi_flag():
    digest = TriageDigest(5, "u", "greenhouse", [], [Resolution(_multi_field(), None, "ask")], [], [])
    assert job_answers.options_of(digest) == {qa.norm_label(CITIES): CITY_OPTIONS}
    assert job_answers.multi_of(digest) == [qa.norm_label(CITIES)]
    plain = FieldSpec(selector="#x", kind="text", label=CITIES)
    digest = TriageDigest(5, "u", "greenhouse", [], [Resolution(plain, None, "ask")], [], [])
    assert job_answers.options_of(digest) == {} and job_answers.multi_of(digest) == []


def _parked_from_a_scan(page, monkeypatch):
    """What a run leaves for the student: the scan's own capture, through the digest, into the
    ledger row (options, multi and menus), as autoapply writes it."""
    _prefs(monkeypatch)
    _load(page)
    fields = fill.scan_fields(page, autoapply=True)
    asked = [f for f in fields if f.label.startswith((CITIES[:HEAD], AUTH[:HEAD]))]
    digest = TriageDigest(7, "u", "greenhouse", [], [Resolution(f, None, "ask") for f in asked], [], [])
    blockers = [f"required field needs a human: {CITIES} (unrecognized field)",
                f"required field needs a human: {AUTH} (no stored answer for 'work_authorization')"]
    return digest, blockers


def test_the_student_is_shown_and_picks_from_the_real_list_the_scan_read(page, fast_waits, monkeypatch, http):
    # The review finding: with no options captured, a stored "No" was typed into a menu the student
    # never saw ("No" out of ["No", "No, but I will be in the future"]). Now the scan records the
    # list, the question offers it, and only one exact option of it is accepted.
    digest, blockers = _parked_from_a_scan(page, monkeypatch)
    home = autopilot_state._home()
    _park_with_options(home, 7, blockers, job_answers.options_of(digest))
    path = home / "data" / "autoapply" / "needs-you.jsonl"
    row = [json.loads(x) for x in path.read_text().splitlines()][-1]
    row |= {"multi": job_answers.multi_of(digest), "menus": job_answers.menus_of(digest)}
    path.write_text(json.dumps(row) + "\n")
    asked = {q["label"]: q for q in http.get("/api/autopilot").json()["job_questions"] if q["posting_id"] == 7}
    assert asked[AUTH]["options"] == AUTH_OPTIONS and asked[AUTH].get("menu") and not asked[AUTH].get("multi")
    assert asked[CITIES]["options"] == CITY_OPTIONS and asked[CITIES].get("multi") and not asked[CITIES].get("menu")
    bad = http.post("/api/autopilot/answer-for-job", json={"posting_id": 7, "id": asked[AUTH]["id"], "value": "No, but I will"})
    assert bad.status_code == 400
    # the multi-select takes a list, stored as its encoding, with the options he saw recorded
    for wrong in (["Atlanta", "Boston"], [], "Atlanta"):
        r = http.post("/api/autopilot/answer-for-job", json={"posting_id": 7, "id": asked[CITIES]["id"], "value": wrong})
        assert r.status_code == 400
    ok = http.post("/api/autopilot/answer-for-job",
                   json={"posting_id": 7, "id": asked[CITIES]["id"], "value": ["Atlanta", "New York"]})
    assert ok.status_code == 200
    conn = db.connect(home / "data" / "jobhunt.db")
    key = qa.job_key(7, CITIES)
    assert job_answers.decode_multi(job_answers.get_for_posting(conn, 7)[key]) == ["Atlanta", "New York"]
    assert job_answers.get_options_for_posting(conn, 7)[key] == CITY_OPTIONS
    # and the next run's gate lets exactly that list out
    answers = provenance.lane_answers(
        dict(EMPTY), {}, job=job_answers.get_for_posting(conn, 7), posting_id=7,
        job_options=job_answers.get_options_for_posting(conn, 7),
    )
    [(value, source)] = _passed(answers)
    assert (job_answers.decode_multi(value), source) == (["Atlanta", "New York"], "stored")
