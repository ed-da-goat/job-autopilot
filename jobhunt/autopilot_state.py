"""Autopilot for the browser UI: state, practice and real runs, arming, caps and the daily schedule.

Every function returns the full AutopilotState (see get_state). The submit engine lives in
jobhunt/autoapply.py; the three read functions (status_summary, recent_outcomes, needs_you) are
called through the thin wrappers below, with this home's autoapply folder. Runs are serialised:
one run at a time across practice, real and find-jobs, tracked in data/autopilot_run.state.json and the find-jobs state file.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

from jobhunt import autoapply, eligibility, needs_you_text, paths, procutil, schedule, setup_state
from jobhunt import answer_bank
from jobhunt.apply_assist import job_answers, profile_store, provenance
from jobhunt.apply_assist import questions as qa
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


# --- engine reads -----------------------------------------------------------------------------
# The engine (jobhunt/autoapply.py) owns the files; these pass it this home's autoapply folder.


def engine_status(conn: sqlite3.Connection) -> dict:
    """{armed, armed_at, dry_runs_done, dry_runs_needed, submit_mode, today_submitted, today_parked}."""
    raw = autoapply.status_summary(_root(), conn=conn)
    return {
        "armed": bool(raw["armed"]),
        "armed_at": str(raw["armed_at"] or ""),
        "dry_runs_done": int(raw["dry_runs_done"]),
        "dry_runs_needed": int(raw["dry_runs_needed"] or DRY_RUNS_NEEDED),
        "submit_mode": raw.get("submit_mode"),
        "today_submitted": int(raw["today_submitted"] or 0),
        "today_parked": int(raw["today_parked"] or 0),
    }


def recent_outcomes(conn: sqlite3.Connection, limit: int = 50) -> list[dict]:
    """The ledger's newest outcomes. A stopped or parked one carries `items`, the same plain
    to-do lines Needs you shows; the raw reason stays beside it for the log."""
    rows = autoapply.recent_outcomes(conn, limit=limit, root=_root())
    for row in rows:
        if row.get("outcome") in ("parked", "blocked") and row.get("reason"):
            row["items"] = needs_you_text.plain_items({"reason": row["reason"]})
    return rows


def _remaining(item: dict, answers: dict[str, str]) -> list[str]:
    """The item's blockers that a stored answer has not settled since: an answered question
    leaves the list, whatever stays (a consent, a question about the company, a clipped label)
    is for the student to do on the form."""
    out = []
    for blocker in qa.blockers_of(item):
        q = qa.storable_question(blocker)
        if q is not None and _answered(answers, q["id"]):
            continue
        out.append(blocker)
    return out


def needs_you(conn: sqlite3.Connection) -> list[dict]:
    """The items for the view: plain to-do lines instead of the engine's raw reason, which
    stays in the ledger for debugging and is never sent to the page. A practice run that was
    blocked is here too, as a click-mode park is: its entry is written by the same engine path."""
    answers = profile_store.get_answers(conn)
    out = []
    for item in autoapply.needs_you(conn, root=_root(), detail=True):
        listed = qa.blockers_of(item)
        left = _remaining(item, answers)
        if listed and not left:
            continue  # every question it waited on has an answer now
        out.append({
            "posting_id": item["posting_id"], "company": item.get("company", ""),
            "title": item.get("title", ""), "url": item.get("url", ""),
            "items": needs_you_text.plain_items({**item, "blockers": left}),
        })
    return out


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


# Why the engine passed a posting over (autoapply _skip_reason), in the words a student reads.
_SKIP_WORDS = {
    "already_dry_run": "already practised",
    "dry_company_cap": "already practised at that company",
    "dry_ats_limit": "enough practised on that job site already",
    "blocked_recently": "waiting on your answers",
    "company_cap": "applied to that company already",
    "company_blocked_this_run": "that company's form was already blocked in this run",
    "company_attempts_this_run": "that company was already tried in this run",
    "hand_worked": "you already worked on it yourself",
    "submitted_marker": "already sent",
    "already_submitted": "already sent",
    "not_active": "no longer open",
    "ats_not_allowed": "job site not supported",
}
_MORE_JOBS = "Find more jobs or widen your cities to practise more."


def _skip_phrase(reason: str) -> str:
    if reason.startswith("hard_req:"):
        return "asks for more than your resume shows"
    if reason.startswith("not_ready:"):
        return "not ready yet (resume or review missing)"
    return _SKIP_WORDS.get(reason, "not eligible")


def practice_report(log_text: str, done: int, needed: int) -> str:
    """One plain line for a finished practice run, read from the engine's summary in the log:
    how many forms it filled, how many postings it passed over and why, and what to do next.
    The caps stay as they are; this only says what they did."""
    ran = re.search(r"(\d+) reached the browser", log_text)
    stop = re.search(r"^stopped: (.*)$", log_text, re.M)
    skipped_line = re.search(r"^skipped: (.*)$", log_text, re.M)
    skips: dict[str, int] = {}
    for part in (skipped_line.group(1).split(", ") if skipped_line else []):
        name, _, count = part.rpartition(" ")
        if name and count.isdigit():
            skips[name] = int(count)
    n = int(ran.group(1)) if ran else 0
    out = [f"Ran {n}."]
    if skips:
        phrases: list[str] = []
        for name in sorted(skips, key=lambda k: -skips[k]):
            phrase = _skip_phrase(name)
            if phrase not in phrases:
                phrases.append(phrase)
        out.append(f"{sum(skips.values())} skipped: {', '.join(phrases)}.")
    reason = stop.group(1).strip() if stop else ""
    if done >= needed:
        out.append(f"All {needed} practice runs are done.")
    else:
        out.append(f"{done} of {needed} practice runs done.")
        if reason.startswith("pool exhausted") or (n < PRACTICE_LIMIT and not reason.startswith("limit")):
            out.append(_MORE_JOBS)
        if reason and not reason.startswith(("pool exhausted", "limit reached", "dry run complete")):
            out.append("It stopped early. Check Needs you, then try again.")
    return " ".join(out)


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
        if kind == "practice":
            try:
                log = (_home() / RUN_LOG_REL).read_text(encoding="utf-8", errors="replace")
            except OSError:
                log = ""
            text = practice_report(log, info["dry_runs_done"], info["dry_runs_needed"])
        else:
            text = "The run finished. Check the list below for anything that needs you."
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
        "submit": read_submit_mode(),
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
        "questions": questions(conn),
        "job_questions": job_questions(conn),
    }


# --- questions holding up applications ---------------------------------------------------------


def _answered(answers: dict[str, str], qid: str) -> bool:
    return bool(str(answers.get(qid) or "").strip())


def _all_questions(conn: sqlite3.Connection) -> list[dict]:
    """Every unanswered storable question: the ones parked forms wait on (with how many and
    which companies), then the standard questions nobody has been asked yet (blocks 0).
    Sorted by blocks, most first."""
    answers = profile_store.get_answers(conn)
    standing = provenance.standing_values()
    found: dict[str, dict] = {}
    for item in autoapply.needs_you(conn, root=_root(), detail=True):
        if item.get("status") not in ("blocked", None, ""):
            continue
        for q in qa.questions_of(item):
            if _answered(answers, q["id"]):
                continue
            row = found.setdefault(q["id"], {**q, "blocks": 0, "companies": [], "postings": []})
            row["blocks"] += 1
            row["postings"].append(item["posting_id"])
            company = str(item.get("company") or "")
            if company and company not in row["companies"]:
                row["companies"].append(company)
    for key, wording in qa.STANDARD.items():
        if key in found or _answered(answers, key) or standing.get(key):
            continue
        found[key] = {"id": key, "label": wording, "key": key, "kind": qa.kind_of(key, wording),
                      "blocks": 0, "companies": [], "postings": []}
    return sorted(found.values(), key=lambda r: (-r["blocks"], r["label"].casefold()))


def questions(conn: sqlite3.Connection) -> list[dict]:
    out = []
    for row in _all_questions(conn):
        shown = {k: row[k] for k in ("id", "label", "key", "kind", "blocks", "companies")}
        out.append(shown)
    return out


def answer_question(conn: sqlite3.Connection, qid: object, value: object) -> dict:
    """Store the student's answer to one question and put the postings it blocked back in the
    queue (their park marker only). Nothing is filled or submitted here."""
    if not isinstance(qid, str) or not isinstance(value, str):
        raise SetupError("Choose a question and type an answer.", 400)
    value = " ".join(value.split())
    if not value:
        raise SetupError("Type an answer first.", 400)
    if len(value) > 300:
        raise SetupError("That answer is too long. Keep it to a short line.", 400)
    rows = {r["id"]: r for r in _all_questions(conn)}
    row = rows.get(qid)
    label = row["label"] if row else qid
    if row is None and not qid.startswith(qa.CUSTOM_PREFIX) and qid not in qa.SENSITIVE_KEYS | qa.POSTING_DERIVED_KEYS:
        raise SetupError("That question is not in the list.", 400)
    why = qa.refusal(qid, label)
    if not why and qid.startswith(qa.CUSTOM_PREFIX) and qa.is_company_dependent(label):
        why = "answer this one on the form yourself: it is about the company, so one answer cannot fit every form."
    if why:
        raise SetupError(why[0].upper() + why[1:], 400)
    if row is None:
        raise SetupError("That question is not in the list.", 400)
    if _refresh_run(conn).get("state") == "running":
        raise SetupError("A run is going. Save your answer when it finishes.", 409)
    if row["kind"] == "yesno":
        word = value.casefold().rstrip(".")
        if word not in ("yes", "no"):
            raise SetupError("Answer Yes or No.", 400)
        value = "Yes" if word == "yes" else "No"
    profile_store.set_answer(conn, qid, value)
    answers = profile_store.get_answers(conn)
    blocked_ids = [int(p) for p in row["postings"] if isinstance(p, int)]
    sent = {
        r["posting_id"]
        for r in conn.execute("SELECT posting_id FROM applications WHERE submitted_at IS NOT NULL")
    }
    blocked_ids = [p for p in blocked_ids if p not in sent]  # never reopen one already sent
    settled = []
    by_posting = {i["posting_id"]: i for i in autoapply.needs_you(conn, root=_root(), detail=True)}
    for pid in blocked_ids:
        item = by_posting.get(pid)
        if item is not None and not _remaining(item, answers):
            settled.append(pid)
    autoapply.requeue_blocked(_root(), blocked_ids, settled=settled)
    return get_state(conn)


def job_questions(conn: sqlite3.Connection) -> list[dict]:
    """The questions a parked form waits on that the student may answer for that one posting:
    {posting_id, company, title, id, label, kind, options}. Options are the form's own."""
    out = []
    for item in autoapply.needs_you(conn, root=_root(), detail=True):
        pid = item["posting_id"]
        if item.get("status") not in ("blocked", None, "") or not isinstance(pid, int):
            continue
        done = job_answers.answered_labels(conn, pid)
        for q in qa.job_questions_of(item):
            if q["norm"] in done and not _essay_too_long(conn, pid, q):
                continue
            out.append({"posting_id": pid, "company": item.get("company", ""), "title": item.get("title", ""),
                        **{k: q[k] for k in ("id", "label", "kind", "options")},
                        **({"max": q["max"]} if q.get("kind") == "essay" and q.get("max") else {}),
                        **({"multi": True} if q.get("multi") else {}),
                        **({"menu": True} if q.get("menu") and not q.get("multi") else {}),
                        **({"section": q["section"]} if q.get("section") else {})})
    return out


def _essay_too_long(conn: sqlite3.Connection, posting_id: int, q: dict) -> bool:
    """An essay already saved for this label that the box now refuses for length (the form's
    limit changed, or the run read it after the save): offered again so the student can shorten it."""
    limit = q.get("max") if q.get("kind") == "essay" else 0
    if not isinstance(limit, int) or limit <= 0:
        return False
    row = conn.execute(
        "SELECT value FROM job_answers WHERE posting_id = ? AND label_key = ?", (posting_id, q["norm"])
    ).fetchone()
    return row is not None and qa.utf16_len(str(row["value"]).strip()) > limit


def _essay_question(blocker: str, item: dict) -> dict | None:
    found = qa._essay_blocker(blocker, item.get("essays") if isinstance(item.get("essays"), dict) else {})
    return {"norm": qa.norm_label(found[0])} if found else None


def bank_state(conn: sqlite3.Connection) -> dict:
    """The saved answers for the page, each with the known companies its text names. Served on its
    own (GET /api/autopilot/bank), apart from the page state."""
    companies = answer_bank.known_companies(conn)
    return {"answer_bank": [{**a, "companies": answer_bank.other_companies(a["text"], "", companies)}
                            for a in answer_bank.list_answers(conn)]}


def bank_add(conn: sqlite3.Connection, title: object, text: object) -> dict:
    try:
        answer_bank.add(conn, title, text)
    except ValueError as exc:
        raise SetupError(str(exc), 400) from exc
    return bank_state(conn)


def bank_update(conn: sqlite3.Connection, answer_id: object, title: object, text: object) -> dict:
    try:
        answer_bank.update(conn, answer_id, title, text)
    except ValueError as exc:
        raise SetupError(str(exc), 400) from exc
    return bank_state(conn)


def bank_delete(conn: sqlite3.Connection, answer_id: object) -> dict:
    try:
        answer_bank.delete(conn, answer_id)
    except ValueError as exc:
        raise SetupError(str(exc), 400) from exc
    return bank_state(conn)


def answer_for_job(conn: sqlite3.Connection, posting_id: object, qid: object, value: object,
                   label: object = None, confirm_companies: object = False) -> dict:
    """Store the student's answer to one question for ONE posting, then put that posting back in
    the queue. The question must be one this posting's own parked form is waiting on; a menu
    question takes only the form's own option texts. Nothing is filled or submitted here."""
    if isinstance(posting_id, bool) or not isinstance(posting_id, int):
        raise SetupError("Choose a job and a question.", 400)
    if qid is None and isinstance(label, str):
        qid = qa.custom_key(label)
    rows = [q for q in job_questions(conn) if q["posting_id"] == posting_id and q["id"] == qid]
    if not rows:
        why = qa.job_refusal(label) if isinstance(label, str) else ""
        raise SetupError((why[:1].upper() + why[1:]) if why else "That question is not waiting on this job.", 400)
    row = rows[0]
    try:
        text = job_answers.check_value(row, value)
    except ValueError as exc:
        raise SetupError(str(exc), 400) from exc
    if row.get("kind") == "essay" and confirm_companies is not True:
        # Another company's name in the text is warned about before it is saved for this posting.
        named = answer_bank.other_companies(text, str(row.get("company") or ""), answer_bank.known_companies(conn))
        if named:
            raise SetupError(
                f"This answer names another company: {', '.join(named)}. It is for {row.get('company') or 'this job'}. "
                "Edit it, or confirm that you want to save it for this job.", 409)
    if _refresh_run(conn).get("state") == "running":
        raise SetupError("A run is going. Save your answer when it finishes.", 409)
    job_answers.set_answer(conn, posting_id, row["label"], text, row.get("options") or [])
    sent = conn.execute(
        "SELECT 1 FROM applications WHERE posting_id = ? AND submitted_at IS NOT NULL", (posting_id,)
    ).fetchone()
    if sent is None:
        answers = profile_store.get_answers(conn)
        done = job_answers.answered_labels(conn, posting_id)
        item = next((i for i in autoapply.needs_you(conn, root=_root(), detail=True)
                     if i["posting_id"] == posting_id), None)
        left = [
            b for b in _remaining(item, answers) if not (
                (q := (qa.job_question_from_blocker(b) or _essay_question(b, item))) is not None
                and q["norm"] in done
            )
        ] if item is not None else []
        autoapply.requeue_blocked(_root(), [posting_id], settled=[] if left else [posting_id])
    return get_state(conn)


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
