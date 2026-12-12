"""The locks in front of an unattended Submit: off by default, armed only after reviewable
practice runs, the student's own resume file, no AI deciding a field, capped, one run at a time.
"""

# ruff: noqa: F811 - pytest fixtures imported from test_autoapply are used as argument names
from __future__ import annotations

import dataclasses
import re
from pathlib import Path

import pytest
from typer.testing import CliRunner

from jobhunt import applylock, autoapply, cli, eligibility
from jobhunt.apply_assist import fill, provenance, submit
from jobhunt.apply_assist.mapper import MapperResult
from jobhunt.apply_assist.schema import FieldSpec, FillOutcome, Resolution, TriageDigest
from tests.test_autoapply import (  # noqa: F401 - the imported fixtures apply here too
    PREFS,
    Rig,
    _isolated,
    add,
    add_many,
    conn,
    iso,
    readiness,
    root,
    write_state,
)

REAL_LOAD = eligibility.load_preferences
OWN = b"%PDF-1.4\n% the student's own resume\n"


@pytest.fixture(autouse=True)
def own_resume(request, monkeypatch, tmp_path):
    request.getfixturevalue("_isolated")
    monkeypatch.setenv("JOBHUNT_HOME", str(tmp_path))
    prefs = dataclasses.replace(
        PREFS, resume=dataclasses.replace(PREFS.resume, base_pdf="data/resume.pdf")
    )
    monkeypatch.setattr(eligibility, "user_preferences", lambda: prefs)
    path = tmp_path / "data" / "resume.pdf"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(OWN)
    return path


def run_entry(pid, status="dry_run_ok", ats="greenhouse", company=None, reviewable=True):
    return {
        "posting_id": pid, "at": iso(), "status": status, "ats": ats,
        "company": company or f"company {pid}", "reviewable": reviewable,
    }


def good_runs(status="dry_run_ok", **kwargs):
    sites = ["greenhouse"] * 4 + ["lever"] * 4 + ["ashby"] * 2
    return [run_entry(9000 + i, status, ats, **kwargs) for i, ats in enumerate(sites)]


def arm(root):
    return autoapply.arm(root, approved="I looked at them")


# --- off by default ------------------------------------------------------------------


def test_submit_is_off_by_default(conn, root, monkeypatch):
    def clicked(*args, **kwargs):
        raise AssertionError("a click function was called on a fresh home")

    monkeypatch.setattr(submit, "_click_and_confirm", clicked)  # the one place that clicks
    monkeypatch.setattr(submit, "_hand_off", clicked)
    add_many(conn, 3)
    rig = Rig(conn, root, handoff=autoapply.AutoApplyConfig().handoff)
    summary = rig.run(await_fn=clicked)
    assert autoapply.AutoApplyConfig().handoff is True
    assert summary["mode"] == "dry"
    assert rig.submit.calls and not any(c["live"] for c in rig.submit.calls)
    assert not (root / autoapply.MARKER_DIR).exists()


# --- C3: only the student's own file -------------------------------------------------


def test_click_mode_uploads_the_students_own_file_and_never_tailors(conn, root):
    add(conn)
    rig = Rig(conn, root, autoapply.AutoApplyConfig(resume_mode="tailor", hard_req_filter=False))
    rig.run()
    assert rig.tailor.calls == []
    assert [c["resume_path"].read_bytes() for c in rig.submit.calls] == [OWN]


def test_click_mode_with_no_resume_file_parks(conn, root, own_resume):
    own_resume.unlink()
    add(conn)
    rig = Rig(conn, root, autoapply.AutoApplyConfig(resume_mode="tailor", hard_req_filter=False))
    summary = rig.run()
    assert rig.tailor.calls == [] and rig.submit.calls == []
    assert "no resume PDF" in summary["stop_reason"]


def test_only_the_students_own_bytes_are_tagged_resume(tmp_path, own_resume):
    field = FieldSpec(selector="#r", kind="file", label="Resume", required=True)
    for name, content, expected in (("copy.pdf", OWN, "resume"), ("ai.pdf", OWN + b"x", "")):
        path = tmp_path / name
        path.write_bytes(content)
        res = Resolution(field=field, semantic_key="resume", action="upload", value=str(path))
        assert provenance.source_of(res, {}, str(path)) == expected


# --- H1: the AI mapper decides nothing in click mode ---------------------------------


@pytest.mark.parametrize("type_drafts, asked", [(False, 0), (True, 1)])
def test_the_ai_field_mapper_is_not_asked_in_click_mode(conn, monkeypatch, type_drafts, asked):
    odd = FieldSpec(selector="#q", kind="text", label="Date you completed your last internship")
    calls = []

    def spy(*args, **kwargs):
        calls.append(args)
        return MapperResult(overrides={}, status="ok", cache_hits=0, misses=0, mapped=0, cost_usd=0.0)

    monkeypatch.setattr(fill, "scan_fields", lambda page, **kwargs: [odd])
    monkeypatch.setattr(fill, "mapper_map_unknown", spy)
    fill.run_assist(
        None, 1, "https://job-boards.greenhouse.io/a/jobs/1", {}, None, conn=conn,
        scan_only=True, autoapply=True, type_drafts=type_drafts,
    )
    assert len(calls) == asked


# --- H2: a failed fill does not slip past the honesty gate ---------------------------


@pytest.mark.parametrize(
    "value, readback, source, blocked",
    [
        ("Self-employed", "Self-empl", "", True),
        ("Self-employed", "Self-employed", "", True),
        ("Student", "Stud", "stored", True),
        ("Student", "Student", "stored", False),
    ],
)
def test_an_errored_optional_fill_is_still_judged(value, readback, source, blocked):
    field = FieldSpec(selector="#s", kind="text", label="Employment status", required=False)
    outcome = FillOutcome(field, "employment_status", value, readback, False,
                          error="readback mismatch", source=source)
    digest = TriageDigest(1, "u", "greenhouse", [outcome], [], [], [])
    assert bool(submit._digest_blockers(digest, require_sources=True)) is blocked


# --- H3: arming ----------------------------------------------------------------------


def test_a_hand_written_armed_at_does_nothing(conn, root):
    write_state(root, [], armed_at=iso(), armed_note="typed by hand")
    add(conn)
    assert autoapply.status_summary(root)["armed"] is False
    rig = Rig(conn, root)
    assert rig.run()["mode"] == "dry"
    assert not any(c["live"] for c in rig.submit.calls)
    # Dropped, so the practice runs can never add up and switch it on by themselves.
    assert autoapply.load_state(root)["armed_at"] is None


def test_ten_reviewable_runs_with_one_complete_arm_and_are_honored(conn, root):
    runs = good_runs("blocked")
    runs[0]["status"] = "dry_run_ok"
    write_state(root, runs)
    assert arm(root)["armed_at"]
    info = autoapply.status_summary(root)
    assert info["armed"] is True and info["dry_runs_done"] == 10


@pytest.mark.parametrize(
    "runs, counted",
    [
        (good_runs("blocked", reviewable=False), 0),  # sign-in walls, CAPTCHAs
        (good_runs("blocked"), 9),  # nothing complete: the last place stays open
        ([run_entry(i) for i in range(10)], 4),  # one job site
        (good_runs(company="acme"), 3),  # one company: its live cap of 3, not the ten
        ([run_entry(1)] * 10, 1),  # one posting
    ],
)
def test_runs_that_do_not_count_cannot_arm(root, runs, counted):
    write_state(root, runs)
    with pytest.raises(autoapply.ArmError) as refused:
        arm(root)
    assert "practice run" in str(refused.value) and "digest" not in str(refused.value)
    assert autoapply.status_summary(root)["dry_runs_done"] == counted
    assert autoapply.load_state(root)["armed_at"] is None


@pytest.mark.parametrize(
    "blocker, reviewable",
    [
        ("sign-in wall: a visible password field is on the page", False),
        ("bot challenge: visible hcaptcha challenge", False),
        ("page is not a greenhouse application page: https://example.com", False),
        ("required field needs a human: Why us? (unrecognized field)", True),
    ],
)
def test_a_practice_run_counts_only_when_there_is_a_form_to_review(conn, root, blocker, reviewable):
    pid = add(conn)
    Rig(conn, root, submit={pid: ("blocked", [blocker])}).run()
    assert autoapply.status_summary(root, conn=conn)["dry_runs_done"] == int(reviewable)


# --- M1, M2, M3 ----------------------------------------------------------------------


def test_the_state_folder_follows_the_home_folder_not_the_current_one(tmp_path, monkeypatch):
    home = tmp_path / "home"
    write_state(home / "data" / "autoapply", good_runs())
    monkeypatch.setenv("JOBHUNT_HOME", str(home))
    (tmp_path / "elsewhere").mkdir()
    monkeypatch.chdir(tmp_path / "elsewhere")
    autoapply.arm(approved="I looked at them")
    assert autoapply.status_summary()["armed"] is True


def test_arm_reads_its_config_when_called(root, monkeypatch):
    real = autoapply.AutoApplyConfig
    monkeypatch.setattr(autoapply, "AutoApplyConfig", lambda: real(dry_run_quota=1))
    write_state(root, [run_entry(1)])
    assert arm(root)["armed_at"]


def test_a_second_run_from_another_folder_is_refused(conn, tmp_path, monkeypatch):
    home_root = tmp_path / "home" / "data" / "autoapply"
    (tmp_path / "elsewhere").mkdir()
    monkeypatch.chdir(tmp_path / "elsewhere")
    with applylock.held(tmp_path / "home" / "data" / "apply.lock"):
        with pytest.raises(applylock.ApplySessionActiveError):
            Rig(conn, home_root).run()


# --- caps ----------------------------------------------------------------------------


def hand_edited(monkeypatch, tmp_path, key, value):
    template = eligibility.TEMPLATE_PREFERENCES_PATH.read_text(encoding="utf-8")
    body, found = re.subn(rf"(?m)^{key} = \d+", f"{key} = {value}", template)
    assert found == 1
    path = tmp_path / "prefs.toml"
    path.write_text(body, encoding="utf-8")
    prefs = REAL_LOAD(path)
    monkeypatch.setattr(eligibility, "user_preferences", lambda: prefs)


def test_a_hand_edited_company_limit_is_held_to_three(conn, root, monkeypatch, tmp_path):
    hand_edited(monkeypatch, tmp_path, "per_company_30d", 100)
    cfg = autoapply.AutoApplyConfig(hard_req_filter=False, company_window_days=1)
    assert (cfg.company_cap, cfg.company_window_days) == (3, 30)
    add_many(conn, 5, company="Acme")
    write_state(root, good_runs(), armed_at=iso(), armed_note="go")
    rig = Rig(conn, root, cfg)
    rig.run()
    assert sum(c["live"] for c in rig.submit.calls) == 3


def test_the_daily_cap_defaults_to_25_and_never_passes_100(monkeypatch, tmp_path):
    assert autoapply.AutoApplyConfig().daily_cap == 25
    hand_edited(monkeypatch, tmp_path, "daily_cap", 5000)
    assert autoapply.AutoApplyConfig().daily_cap == 100
    assert autoapply.AutoApplyConfig(daily_cap=5000).daily_cap == 100


# --- what the tool says about itself -------------------------------------------------


def test_the_text_does_not_say_the_tool_never_clicks_submit(root, monkeypatch):
    help_text = cli.autoapply_app.info.help
    assert "never clicks Submit" not in help_text and "clicks Submit itself" in help_text
    prefs = eligibility.user_preferences()
    prefs = dataclasses.replace(prefs, autoapply=dataclasses.replace(prefs.autoapply, submit="click"))
    monkeypatch.setattr(eligibility, "user_preferences", lambda: prefs)
    write_state(autoapply.default_root(), good_runs())
    armed = CliRunner().invoke(cli.app, ["autoapply", "arm", "--approved", "yes"])
    assert armed.exit_code == 0 and "clicks Submit itself" in armed.output
    repo = Path(__file__).resolve().parents[1]
    readme = (repo / "README.md").read_text(encoding="utf-8")
    assert "known problem" not in readme.lower()
    assert "auto-send always uploads your own resume file" in readme
    assert "has no CLI flag" not in (repo / "Makefile").read_text(encoding="utf-8")
