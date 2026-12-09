"""Autopilot for the browser UI: state, practice and real runs, arming, caps and the daily schedule.

Every function returns the full AutopilotState (see get_state). The submit engine lives in
jobhunt/autoapply.py; the three read functions (status_summary, recent_outcomes, needs_you) are
called through the adapters below, which fall back to reading the engine's files when a function
is missing or has an older shape. Runs are serialised: one run at a time across practice, real
and find-jobs, tracked in data/autopilot_run.state.json and the find-jobs state file.
"""

from __future__ import annotations

import inspect
import json
import os
import sqlite3
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from jobhunt import autoapply, eligibility, paths, procutil, schedule, setup_state
from jobhunt.setup_state import SetupError, SetupInputError

RUN_STATE_REL = "data/autopilot_run.state.json"
RUN_LOG_REL = "data/autopilot_run.log"
AUTOAPPLY_REL = "data/autoapply"
DRY_RUNS_NEEDED = 10
PRACTICE_LIMIT = 10
MAX_DAILY = eligibility.AUTOAPPLY_MAX_CAP
MAX_PER_COMPANY = 3
DEFAULT_DAILY = 25
DEFAULT_TIME = "19:00"
SUBMIT_MODES = ("handoff", "click")

_PROC: subprocess.Popen | None = None


def _home() -> Path:
    return paths.home()


def _root() -> Path:
    return _home() / AUTOAPPLY_REL


def _now() -> str:
    return datetime.now(UTC).isoformat()


# --- engine adapters --------------------------------------------------------------------------


def _call(name: str, conn: sqlite3.Connection, **extra: Any) -> Any:
    """Call autoapply.<name> in either shape: (conn, ...) for the new engine, (root, conn=) for today's."""
    func = getattr(autoapply, name, None)
    if func is None:
        raise AttributeError(name)
    params = list(inspect.signature(func).parameters)
    if params and params[0] == "conn":
        return func(conn, **extra)
    return func(_root(), conn=conn, **extra) if "conn" in params else func(_root(), **extra)


def _engine_state() -> dict:
    return autoapply.load_state(_root())


def engine_status(conn: sqlite3.Connection) -> dict:
    """{armed, armed_at, dry_runs_done, dry_runs_needed, submit_mode, today_submitted, today_parked}."""
    try:
        raw = _call("status_summary", conn)
        if not isinstance(raw, dict):
            raise TypeError("status_summary")
    except Exception:
        raw = {}
    state = _engine_state()
    done = raw.get("dry_runs_done", raw.get("dry_runs"))
    if isinstance(done, bool) or not isinstance(done, int):
        done = autoapply._dry_counts(state, conn)[0]
    submitted = raw.get("today_submitted", raw.get("submitted_today", 0))
    parked = raw.get("today_parked", raw.get("needs_you", 0))
    return {
        "armed": bool(raw.get("armed", bool(state["armed_at"]))),
        "armed_at": str(raw.get("armed_at") or state["armed_at"] or ""),
        "dry_runs_done": done,
        "dry_runs_needed": int(raw.get("dry_runs_needed") or DRY_RUNS_NEEDED),
        "submit_mode": raw.get("submit_mode"),
        "today_submitted": int(submitted or 0),
        "today_parked": int(parked or 0),
    }


_OUTCOME_FROM_STATUS = {"dry_run_ok": "dry_run", "blocked": "blocked"}


def recent_outcomes(conn: sqlite3.Connection, limit: int = 50) -> list[dict]:
    try:
        rows = _call("recent_outcomes", conn, limit=limit)
        if isinstance(rows, list):
            return rows[:limit]
    except Exception:
        pass
    out = []
    for entry in reversed(_engine_state()["dry_runs"]):
        pid = entry.get("posting_id")
        row = conn.execute(
            "SELECT company, title FROM postings WHERE id = ?", (pid,)
        ).fetchone() if isinstance(pid, int) else None
        out.append({
            "posting_id": pid,
            "company": row[0] if row else "",
            "title": row[1] if row else "",
            "outcome": _OUTCOME_FROM_STATUS.get(str(entry.get("status")), "parked"),
            "reason": "",
            "screenshot": "",
            "at": str(entry.get("at") or ""),
        })
        if len(out) >= limit:
            break
    return out


def needs_you(conn: sqlite3.Connection) -> list[dict]:
    try:
        rows = _call("needs_you", conn)
        if isinstance(rows, list):
            return rows
    except Exception:
        pass
    try:
        text = (_root() / autoapply.NEEDS_YOU_FILE).read_text(encoding="utf-8")
    except OSError:
        return []
    return [
        {"posting_id": None, "company": line[3:].strip(), "title": "", "url": "", "reason": "", "question": ""}
        for line in text.splitlines()
        if line.startswith("## ")
    ]


# --- run tracking -----------------------------------------------------------------------------


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_run(**changes: object) -> dict:
    data = _read_json(_home() / RUN_STATE_REL)
    data.update(changes)
    setup_state._write_atomic(_home() / RUN_STATE_REL, json.dumps(data, indent=2))
    return data


def _refresh_run(conn: sqlite3.Connection) -> dict:
    """Current run record; settles a run whose process ended."""
    job = _read_json(_home() / RUN_STATE_REL)
    if job.get("state") != "running":
        return job
    kind = str(job.get("kind", ""))
    if _PROC is not None:
        code = _PROC.poll()
        if code is None:
            return job
    else:
        pid = job.get("pid")
        if isinstance(pid, int) and procutil.pid_alive(pid):
            return job
        code = None
    if code == 0:
        info = engine_status(conn)
        text = (
            f"Practice finished: {info['dry_runs_done']} of {info['dry_runs_needed']} practice runs done."
            if kind == "practice"
            else "The run finished. Check the list below for anything that needs you."
        )
        return _write_run(state="done", finished_at=_now(), message=text)
    return _write_run(
        state="failed", finished_at=_now(),
        message="The run stopped before it finished. Try again.",
    )


def _busy(conn: sqlite3.Connection) -> bool:
    if _refresh_run(conn).get("state") == "running":
        return True
    return setup_state._refresh_job(conn).get("state") == "running"


def run_busy(conn: sqlite3.Connection) -> bool:
    """True while a practice or real run is going (find-jobs asks this before it starts)."""
    return _refresh_run(conn).get("state") == "running"


def _start(conn: sqlite3.Connection, kind: str, limit: int | None) -> dict:
    global _PROC
    home = _home()
    argv = [sys.executable, "-u", "-m", "jobhunt", "autoapply", "run"]
    if limit:
        argv += ["--limit", str(limit)]
    env = {**os.environ, "JOBHUNT_HOME": str(home), "PYTHONUNBUFFERED": "1"}
    log = home / RUN_LOG_REL
    log.parent.mkdir(parents=True, exist_ok=True)
    with open(log, "w", encoding="utf-8") as handle:
        _PROC = subprocess.Popen(
            argv, cwd=str(home), env=env, stdout=handle, stderr=subprocess.STDOUT,
            start_new_session=os.name != "nt",
        )
    _write_run(
        state="running", kind=kind, pid=_PROC.pid, started_at=_now(), finished_at="",
        message="Practice is running. Chrome will open." if kind == "practice" else "A run is going. Chrome will open.",
    )
    return get_state(conn)


def start_practice(conn: sqlite3.Connection) -> dict:
    if _busy(conn):
        raise SetupError("Something is already running. Wait for it to finish.", 409)
    if engine_status(conn)["armed"]:
        raise SetupError("Autopilot is armed, so this would be a real run. Turn it off first to practice.", 400)
    return _start(conn, "practice", PRACTICE_LIMIT)


def start_real(conn: sqlite3.Connection) -> dict:
    if _busy(conn):
        raise SetupError("Something is already running. Wait for it to finish.", 409)
    if not engine_status(conn)["armed"]:
        raise SetupError("Autopilot is not armed. Finish the practice runs and turn it on first.", 400)
    return _start(conn, "real", None)


# --- preferences ------------------------------------------------------------------------------


def _prefs() -> dict:
    return setup_state._read_prefs()


def _set_prefs(*items: tuple[str, str, str]) -> None:
    setup_state.ensure_files()

    def edit(text: str) -> str:
        for table, key, rendered in items:
            text = setup_state.set_table_key(text, table, key, rendered)
        return text

    setup_state._edit_prefs(edit)


def _cap(value: object, default: int, top: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        return default
    return max(1, min(value, top))


def read_caps() -> dict:
    table = _prefs().get("autoapply")
    table = table if isinstance(table, dict) else {}
    return {
        "daily": _cap(table.get("daily_cap"), DEFAULT_DAILY, MAX_DAILY),
        "per_company_30d": _cap(table.get("per_company_30d"), MAX_PER_COMPANY, MAX_PER_COMPANY),
        "max_daily": MAX_DAILY,
    }


def read_submit_mode() -> str:
    table = _prefs().get("autoapply")
    value = table.get("submit") if isinstance(table, dict) else None
    return value if value in SUBMIT_MODES else "handoff"


def read_schedule() -> dict:
    table = _prefs().get("schedule")
    table = table if isinstance(table, dict) else {}
    value = table.get("time")
    try:
        schedule.parse_time(value)
    except schedule.ScheduleError:
        value = DEFAULT_TIME
    try:
        installed = bool(schedule.status()["installed"])
    except OSError:
        installed = False
    return {
        "enabled": table.get("enabled") is True,
        "time": value,
        "installed": installed,
        "how": schedule.how() if installed else "",
    }


# --- state ------------------------------------------------------------------------------------


def get_state(conn: sqlite3.Connection) -> dict:
    info = engine_status(conn)
    job = _refresh_run(conn)
    run_state = job.get("state") if job.get("state") in ("running", "done", "failed") else "idle"
    return {
        "armed": info["armed"],
        "armed_at": info["armed_at"],
        "submit": info["submit_mode"] if info["submit_mode"] in SUBMIT_MODES else read_submit_mode(),
        "dry_runs": {"done": info["dry_runs_done"], "needed": info["dry_runs_needed"]},
        "caps": read_caps(),
        "today": {"submitted": info["today_submitted"], "parked": info["today_parked"]},
        "run": {
            "state": run_state,
            "kind": str(job.get("kind", "")) if run_state != "idle" else "",
            "message": str(job.get("message", "")) if run_state != "idle" else "",
            "started_at": str(job.get("started_at", "")),
            "finished_at": str(job.get("finished_at", "")),
        },
        "schedule": read_schedule(),
        "recent": recent_outcomes(conn),
        "needs_you": needs_you(conn),
    }


# --- actions ----------------------------------------------------------------------------------


def arm(conn: sqlite3.Connection, submit: object, statement: object) -> dict:
    if submit not in SUBMIT_MODES:
        raise SetupError('Choose "click" or "handoff" for how forms are submitted.', 400)
    if not isinstance(statement, str) or not statement.strip():
        raise SetupError("Type the approval statement before turning autopilot on.", 400)
    try:
        autoapply.arm(_root(), approved=statement)
    except autoapply.ArmError as exc:
        raise SetupError(str(exc), 400) from exc
    _set_prefs(("autoapply", "submit", json.dumps(submit)))
    return get_state(conn)


def disarm(conn: sqlite3.Connection) -> dict:
    autoapply.disarm(_root())
    return get_state(conn)


def save_caps(conn: sqlite3.Connection, payload: object) -> dict:
    body = payload if isinstance(payload, dict) else {}
    errors: dict[str, str] = {}
    for key, top in (("daily", MAX_DAILY), ("per_company_30d", MAX_PER_COMPANY)):
        value = body.get(key)
        if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= top:
            errors[key] = f"Enter a whole number from 1 to {top}."
    if errors:
        raise SetupInputError(errors)
    _set_prefs(
        ("autoapply", "daily_cap", str(body["daily"])),
        ("autoapply", "per_company_30d", str(body["per_company_30d"])),
    )
    return get_state(conn)


def save_schedule(conn: sqlite3.Connection, payload: object) -> dict:
    body = payload if isinstance(payload, dict) else {}
    errors: dict[str, str] = {}
    enabled = body.get("enabled")
    if not isinstance(enabled, bool):
        errors["enabled"] = "Choose on or off."
    when = body.get("time", read_schedule()["time"])
    try:
        schedule.parse_time(when)
    except schedule.ScheduleError as exc:
        errors["time"] = str(exc)
    if errors:
        raise SetupInputError(errors)
    try:
        if enabled:
            schedule.install(when)
        else:
            schedule.remove()
    except (schedule.ScheduleError, OSError) as exc:
        raise SetupError(str(exc) or "The schedule could not be changed.", 400) from exc
    _set_prefs(("schedule", "enabled", "true" if enabled else "false"), ("schedule", "time", json.dumps(when)))
    return get_state(conn)


def screenshot_file(rel: str) -> Path | None:
    """The PNG at `rel` under <home>/data/autoapply, or None for anything else."""
    if not isinstance(rel, str) or not rel or "\x00" in rel or "\\" in rel:
        return None
    if Path(rel).is_absolute() or ".." in Path(rel).parts:
        return None
    base = _root().resolve()
    target = (base / rel).resolve()
    if not target.is_relative_to(base) or not target.is_file() or target.suffix.lower() != ".png":
        return None
    return target
