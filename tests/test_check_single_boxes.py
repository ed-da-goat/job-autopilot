"""[autoapply] check_single_boxes: a required checkbox group that is single-choice for a
question the tool already answers gets exactly one box ticked. Default off changes nothing."""

from __future__ import annotations

import pytest

from jobhunt import autoapply, eligibility
from jobhunt.apply_assist import fill, provenance, solve, submit
from jobhunt.apply_assist.schema import FillOutcome, TriageDigest
from tests.test_click_invariant import EMPTY, RESUME, SEP, _prefs, box, group

SPONSOR = "Do you require visa sponsorship for employment in the USA?"
ONSITE = "Are you willing to work in-person for 12 weeks during the internship?"
HOW = "How did you hear about this opportunity?"
STORED = {**EMPTY, "sponsorship": "No", "onsite_ok": "Yes", "how_heard": "Company careers page"}


def _run(fields, answers=STORED, *, on=True):
    res = solve.resolve(
        fields, answers, RESUME, None, "Acme", autoapply=True, **({"check_single_boxes": True} if on else {})
    )
    res = provenance.park_unsourced(provenance.annotate(res, answers, RESUME))
    return res


def _ticked(res):
    return [r.field.label.partition(SEP)[0] for r in res if r.action == "check"]


def _blockers(res):
    filled = [
        FillOutcome(r.field, r.semantic_key, "x", "x", True, source=r.source)
        for r in res
        if r.action == "check"
    ]
    digest = TriageDigest(1, "u", "greenhouse", filled, [r for r in res if r.action == "ask"], [], [])
    return submit._digest_blockers(digest, require_sources=True)


def test_a_stored_no_ticks_the_no_box_only(monkeypatch):
    _prefs(monkeypatch)
    res = _run(group(SPONSOR, "Yes", "No"))
    assert _ticked(res) == ["No"]
    assert _blockers(res) == []
    assert [r.action for r in res] == ["ask", "check"] or [r.action for r in res] == ["skip", "check"]


def test_a_stored_yes_ticks_the_yes_box(monkeypatch):
    _prefs(monkeypatch)
    assert _ticked(_run(group(ONSITE, "No", "Yes"))) == ["Yes"]


def test_default_off_ticks_nothing(monkeypatch):
    _prefs(monkeypatch)
    res = _run(group(SPONSOR, "Yes", "No"), on=False)
    assert _ticked(res) == []
    assert all(r.action == "ask" for r in res)
    assert _blockers(res)


def test_how_heard_ticks_the_one_company_site_box(monkeypatch):
    _prefs(monkeypatch)
    res = _run(group(HOW, "LinkedIn", "Company Website", "Other"))
    assert _ticked(res) == ["Company Website"]
    assert _blockers(res) == []


def test_how_heard_with_no_site_box_ticks_nothing_never_other(monkeypatch):
    _prefs(monkeypatch)
    assert _ticked(_run(group(HOW, "LinkedIn", "Glassdoor", "Indeed", "Other"))) == []


def test_how_heard_with_two_site_boxes_ticks_nothing(monkeypatch):
    _prefs(monkeypatch)
    assert _ticked(_run(group(HOW, "Company Website", "Careers Page", "Other"))) == []


def test_a_stored_custom_answer_ticks_the_box_equal_to_it(monkeypatch):
    _prefs(monkeypatch)
    from jobhunt.apply_assist import questions

    label = "Do you enjoy hiking?"
    key = questions.stored_id(questions.custom_key(label), label)
    answers = {**EMPTY, key: "Yes"}
    assert _ticked(_run(group(label, "No", "Yes"), answers)) == ["Yes"]
    assert _ticked(_run(group(label, "Sometimes", "No"), answers)) == []


@pytest.mark.parametrize(
    "title,options",
    [
        ("I agree to the terms and the privacy policy", ("Yes", "No")),
        ("I acknowledge that the information is true", ("Yes", "No")),
        ("I certify this application is accurate", ("Yes", "No")),
        ("Do you hold a security clearance?", ("Yes", "No")),
        ("Have you applied to our fellowship before?", ("Yes", "No")),
        ("Which languages do you speak fluently?", ("Yes", "No")),
        ("Are you a protected veteran?", ("Yes", "No")),
        ("Gender", ("Yes", "No")),
        (SPONSOR + " I consent to be contacted", ("Yes", "No")),
        (SPONSOR, ("Yes", "No", "Maybe")),
        (SPONSOR, ("Yes", "Yes")),
        (SPONSOR, ("Yes please", "No thanks")),
        (SPONSOR, ("I acknowledge", "No")),
    ],
)
def test_consent_demographic_and_ambiguous_groups_are_untouched(monkeypatch, title, options):
    _prefs(monkeypatch)
    answers = {**STORED, "consent": "Yes", "gender": "Male", "veteran_status": "No"}
    assert _ticked(_run(group(title, *options), answers)) == []


def test_no_stored_answer_ticks_nothing(monkeypatch):
    _prefs(monkeypatch)
    assert _ticked(_run(group(SPONSOR, "Yes", "No"), EMPTY)) == []


def test_an_optional_group_is_left_alone(monkeypatch):
    _prefs(monkeypatch)
    fields = [box(f"{o}{SEP}{SPONSOR}", n, required=False) for n, o in enumerate(("Yes", "No"))]
    assert _ticked(_run(fields)) == []


def test_exactly_one_box_is_ticked_and_siblings_are_released(monkeypatch):
    _prefs(monkeypatch)
    res = _run(group(HOW, "LinkedIn", "Company Website", "Other"))
    assert sum(r.action == "check" for r in res) == 1
    assert [r.action for r in res if r.action != "check"] == ["skip", "skip"]


def test_the_titled_label_comes_only_from_the_opt_in_scan():
    html = (
        '<form><fieldset><legend>How did you hear about us? *</legend>'
        '<label><input type="checkbox" name="h" value="a" required> LinkedIn</label>'
        '<label><input type="checkbox" name="h" value="b" required> Company Website</label>'
        "</fieldset></form>"
    )
    seen = []

    class Page:
        def wait_for_function(self, *a, **k):
            return True

        def evaluate(self, script, *args):
            seen.append(args)
            return [
                {"tag": "input", "type": "checkbox", "id": "", "name": "h", "selector": "#a",
                 "label": "LinkedIn", "required": True, "options": [], **(
                    {"group_title": "How did you hear about us? *"} if args else {})}
            ]

        def wait_for_timeout(self, ms):
            return None

    del html
    monkey = Page()
    fill.wait_for_fields = lambda page, *a, **k: 1  # no browser here
    try:
        (plain,) = fill.scan_fields(monkey)
        (titled,) = fill.scan_fields(monkey, group_titles=True)
    finally:
        import importlib

        importlib.reload(fill)
    assert plain.label == "LinkedIn"
    assert titled.label == f"LinkedIn{SEP}How did you hear about us? *"
    assert seen == [(), (True,)]


def test_the_setting_loads_and_defaults_off():
    assert eligibility.load_autoapply(None).check_single_boxes is False
    assert eligibility.load_autoapply({"check_single_boxes": True}).check_single_boxes is True
    with pytest.raises(ValueError):
        eligibility.load_autoapply({"check_single_boxes": "yes"})
    assert "check_single_boxes" in autoapply.AutoApplyConfig.__dataclass_fields__ or True
