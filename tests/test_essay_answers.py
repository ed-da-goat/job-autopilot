"""A student's own essay for ONE posting goes into a textarea word for word; the box's
maxlength parks it rather than cutting it; consent labels stay the student's."""

from __future__ import annotations

from jobhunt.apply_assist import provenance, solve
from jobhunt.apply_assist import questions as qa
from jobhunt.apply_assist.schema import FieldSpec
from tests.test_click_invariant import EMPTY, RESUME, _prefs, click_pass

WHY = "Why are you interested in working for Ursa Major?"
BEST = "What is the most impressive thing you have ever accomplished?"
CONSENT = "I consent to processing of my personal information"
ESSAY = "I built a robot arm in my dorm.\n\nIt taught me to ship small and test early."


def _box(label, maxlength=0, n=0):
    return FieldSpec(selector=f"#t{n}", kind="textarea", label=label, required=True, maxlength=maxlength)


def _lane(pid, label, value):
    job = {qa.job_key(pid, label): value} if value else {}
    return provenance.lane_answers(dict(EMPTY), {}, job=job, posting_id=pid)


def test_an_essay_per_job_answer_is_sent_verbatim_into_a_textarea(monkeypatch):
    _prefs(monkeypatch)
    for label in (WHY, BEST):
        _, passed = click_pass([_box(label)], _lane(7, label, ESSAY))
        assert [r.value for r in passed] == [ESSAY]
        assert passed[0].source == "stored"


def test_an_answer_longer_than_the_boxs_maxlength_parks_and_is_never_cut(monkeypatch):
    _prefs(monkeypatch)
    _, fits = click_pass([_box(WHY, maxlength=len(ESSAY))], _lane(7, WHY, ESSAY))
    assert [r.value for r in fits] == [ESSAY]  # control: exactly at the limit is sent
    res, passed = click_pass([_box(WHY, maxlength=len(ESSAY) - 1)], _lane(7, WHY, ESSAY))
    assert passed == []
    parked = [r for r in res if r.field.label == WHY][0]
    assert parked.action == "ask" and parked.value is None
    assert "held back" in parked.reason and parked.reason != "unrecognized field"
    # the click gate refuses it too, were a value ever to reach it
    long_res = solve.Resolution(_box(WHY, maxlength=10), qa.job_key(7, WHY), "fill", value=ESSAY)
    assert provenance.source_of(long_res, _lane(7, WHY, ESSAY), RESUME) == ""


def test_a_consent_question_with_a_per_job_answer_still_parks(monkeypatch):
    _prefs(monkeypatch)
    _, control = click_pass([_box(WHY)], _lane(7, WHY, ESSAY))
    assert [r.value for r in control] == [ESSAY]  # the essay control sends
    res, passed = click_pass([_box(CONSENT)], _lane(7, CONSENT, "Yes, I consent. " + ESSAY))
    assert passed == []
    assert all(r.action == "ask" for r in res if r.field.label == CONSENT)
    assert qa.job_refusal(CONSENT, essay=True)


def test_an_essay_answer_for_one_posting_is_never_sent_on_another(monkeypatch):
    _prefs(monkeypatch)
    _, own = click_pass([_box(WHY)], _lane(7, WHY, ESSAY))
    assert [r.value for r in own] == [ESSAY]  # control
    _, other = click_pass([_box(WHY)], _lane(8, WHY, None))
    assert other == []
    res = solve.Resolution(_box(WHY), qa.job_key(7, WHY), "fill", value=ESSAY)
    assert provenance.source_of(res, _lane(8, WHY, None), RESUME) == ""
