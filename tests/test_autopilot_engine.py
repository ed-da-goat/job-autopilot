"""Engine pieces behind the autopilot contract: submit mode config, answer provenance, the
honesty gate, and the three read functions (status_summary, recent_outcomes, needs_you)."""

from __future__ import annotations

import dataclasses
import json

import pytest

from jobhunt import autoapply, db, eligibility
from jobhunt.apply_assist import provenance, submit
from jobhunt.apply_assist.schema import FieldSpec, FillOutcome, Resolution, TriageDigest


def _field(label, kind="text", required=True):
    return FieldSpec(selector="#x", kind=kind, label=label, required=required)


def test_submit_mode_defaults_to_handoff_and_validates():
    assert eligibility.load_autoapply(None).submit == "handoff"
    assert eligibility.load_autoapply({}).submit == "handoff"
    assert eligibility.load_autoapply({"submit": "click"}).submit == "click"
    assert eligibility.load_autoapply({"submit": " Click "}).submit == "click"
    for bad in ("auto", "", 3, None):
        with pytest.raises(ValueError, match="submit must be one of"):
            eligibility.load_autoapply({"submit": bad})


def test_daily_cap_is_clamped_to_100_and_defaults_to_25():
    assert eligibility.load_autoapply({}).daily_cap == 25
    assert eligibility.load_autoapply({"daily_cap": 5000}).daily_cap == 100
    assert eligibility.load_autoapply({"per_company_30d": 3}).per_company_30d == 3


def test_env_raises_the_daily_ceiling_to_2500_only_when_valid(monkeypatch):
    monkeypatch.delenv("JOBHUNT_MAX_DAILY_CAP", raising=False)
    assert eligibility.max_daily_cap() == 100
    monkeypatch.setenv("JOBHUNT_MAX_DAILY_CAP", "2500")
    assert eligibility.max_daily_cap() == 2500
    assert eligibility.load_autoapply({"daily_cap": 2500}).daily_cap == 2500
    assert eligibility.load_autoapply({"daily_cap": 9000}).daily_cap == 2500
    assert autoapply.AutoApplyConfig(daily_cap=2500).daily_cap == 2500
    for bad in ("2600", "junk", "0", "-5", ""):
        monkeypatch.setenv("JOBHUNT_MAX_DAILY_CAP", bad)
        assert eligibility.max_daily_cap() == 100
        assert eligibility.load_autoapply({"daily_cap": 2500}).daily_cap == 100
        assert autoapply.AutoApplyConfig(daily_cap=2500).daily_cap == 100


ANSWERS = {"first_name": "Taylor", "last_name": "Morgan", "email": "t@example.com", "degree": "BS CS GPA 3.5"}


@pytest.mark.parametrize(
    "res, want",
    [
        (Resolution(_field("Email"), "email", "fill", value="t@example.com"), "stored"),
        (Resolution(_field("Full name"), "full_name", "fill", value="Taylor Morgan"), "derived"),
        (Resolution(_field("Phone"), "phone", "fill", value="555"), ""),  # nothing stored for it
        (Resolution(_field("Essay"), "k", "fill", value="x", draft=True), "draft"),
        (Resolution(_field("I agree"), "consent", "fill", value="I agree"), ""),
        (Resolution(_field("SMS"), "sms_optin", "fill", value="No"), ""),
        (Resolution(_field("Gender", "select"), "gender", "fill", value="Decline to self identify"), "eeo_decline"),
        (Resolution(_field("Gender", "select"), "gender", "fill", value="Male"), ""),
        (Resolution(_field("Privacy"), None, "check", reason="required legal acknowledgment"), ""),
        (Resolution(_field("Resume", "file"), "resume", "upload", value="/r.pdf"), "resume"),
        (Resolution(_field("Cover", "file"), "cover_letter", "upload", value="/c.pdf"), ""),
        (Resolution(_field("GPA"), "gpa", "fill", value="3.5"), "derived"),
        (Resolution(_field("Mystery"), None, "fill", value="guess"), ""),
    ],
)
def test_provenance_names_the_source_or_nothing(res, want, tmp_path, monkeypatch):
    own = tmp_path / "r.pdf"
    own.write_bytes(b"%PDF-1.4 own resume")
    prefs = eligibility.user_preferences()
    prefs = dataclasses.replace(prefs, resume=dataclasses.replace(prefs.resume, base_pdf=str(own)))
    monkeypatch.setattr(eligibility, "user_preferences", lambda: prefs)
    if res.value == "/r.pdf":
        res = dataclasses.replace(res, value=str(own))
    assert provenance.source_of(res, ANSWERS, str(own)) == want


def _digest(*outcomes):
    return TriageDigest(1, "u", "greenhouse", list(outcomes), [], [], [])


def test_honesty_gate_blocks_unsourced_values_with_the_question():
    good = FillOutcome(_field("Email"), "email", "t@example.com", "t@example.com", True, source="stored")
    bad = FillOutcome(_field("Why us?"), "k", "because", "because", True, source="")
    assert submit._digest_blockers(_digest(good), require_sources=True) == []
    blockers = submit._digest_blockers(_digest(good, bad), require_sources=True)
    assert len(blockers) == 1 and 'honesty gate' in blockers[0] and '"Why us?"' in blockers[0]
    assert autoapply._question_of(blockers[0]) == "Why us?"
    # handoff mode and the gate without the flag are unchanged
    assert submit._digest_blockers(_digest(good, bad), handoff=True, require_sources=True) == []


def test_outcome_words_and_questions():
    assert autoapply._outcome_kind("dry_run_ok", "") == "dry_run"
    assert autoapply._outcome_kind("submitted", "confirmed") == "submitted"
    assert autoapply._outcome_kind("handed_off", "") == "handed_off"
    assert autoapply._outcome_kind("blocked", 'honesty gate: no answer ... "Q?"') == "parked"
    assert autoapply._outcome_kind("blocked", "required field needs a human: Essay (x)") == "parked"
    assert autoapply._outcome_kind("blocked", "bot challenge: captcha") == "blocked"
    assert autoapply._outcome_kind("unconfirmed", "no confirmation seen") == "blocked"
    assert autoapply._question_of("required field needs a human: Why us? (long-answer)") == "Why us?"


def test_recent_outcomes_and_needs_you_read_the_ledgers(tmp_path):
    root = tmp_path / "autoapply"
    audit = root / "runs" / "2026-12-09" / "7"
    audit.mkdir(parents=True)
    (audit / "post_submit.png").write_bytes(b"png")
    rows = [
        {"posting_id": 7, "company": "Acme", "title": "Analyst", "status": "unconfirmed",
         "reason": "no confirmation seen", "at": "2026-12-09T10:00:00+00:00", "audit_dir": str(audit)},
        {"posting_id": 8, "company": "Beta", "title": "Intern", "status": "blocked",
         "reason": 'honesty gate: no answer from you stands behind "Why us?" (source: none recorded)',
         "at": "2026-12-09T11:00:00+00:00", "audit_dir": ""},
    ]
    (root / "outcomes.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    (root / "needs-you.jsonl").write_text("".join(json.dumps({**r, "url": "https://x/y", "question": autoapply._question_of(r["reason"])}) + "\n" for r in rows))
    recent = autoapply.recent_outcomes(None, limit=10, root=root)
    assert [r["outcome"] for r in recent] == ["parked", "blocked"]
    assert recent[1]["reason"] == "no confirmation seen"
    assert recent[1]["screenshot"] == "runs/2026-12-09/7/post_submit.png"
    assert recent[0]["screenshot"] == ""
    assert len(autoapply.recent_outcomes(None, limit=1, root=root)) == 1
    waiting = autoapply.needs_you(None, root=root)
    assert {w["posting_id"] for w in waiting} == {7, 8}
    assert [w["question"] for w in waiting if w["posting_id"] == 8] == ["Why us?"]
    assert set(waiting[0]) == {"posting_id", "company", "title", "url", "reason", "question"}


def test_status_summary_takes_a_connection_and_carries_the_contract_keys(tmp_path, monkeypatch):
    monkeypatch.setattr(autoapply, "DEFAULT_ROOT", tmp_path / "autoapply")
    conn = db.connect(tmp_path / "t.db")
    try:
        info = autoapply.status_summary(conn=conn, root=tmp_path / "autoapply")
        info2 = autoapply.status_summary(conn)
    finally:
        conn.close()
    for key in ("armed", "armed_at", "approved_text", "dry_runs_done", "dry_runs_needed", "submit_mode",
                "today_submitted", "today_parked", "caps"):
        assert key in info and key in info2
    assert info["dry_runs_needed"] == 10 and info["submit_mode"] in ("handoff", "click")
    assert info["caps"]["max_daily"] == 100
    assert info["dry_runs"] == info["dry_runs_done"]  # the CLI's own keys are kept
