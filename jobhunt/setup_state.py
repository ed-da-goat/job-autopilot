"""Browser setup: read and write the student's setup in the same local files `jobhunt init` uses.

Everything the Setup view shows lives in data/answers.local.md, data/search-preferences.local.toml,
the application_answers table and data/resume.pdf. Nothing is kept in a second place except a small
sidecar (data/setup.local.json) for the few values those files have no slot for (graduation month
and year, the uploaded file's display name).

Truthfulness rule: the shipped templates carry an example person (name, school, salary, an employer,
pronouns, ...). A student set up in the browser never inherits any of it. Every standing answer is
either something the student typed into the form or is removed, so an unset answer is asked at
fill time, never guessed. See `scrub_example_persona`.
"""

from __future__ import annotations

import io
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import tomllib
import zipfile
from datetime import UTC, date, datetime
from pathlib import Path

from jobhunt import fields, paths, procutil
from jobhunt.apply_assist import cover_template, self_id
from jobhunt import terms as terms_filter
from jobhunt.gradwindow import degree_level_of

MAX_RESUME_BYTES = 5 * 1024 * 1024
ANSWERS_REL = "data/answers.local.md"
PREFS_REL = "data/search-preferences.local.toml"
FACTS_REL = "data/facts.local.md"
PROFILE_REL = "PROFILE.md"
RESUME_PDF_REL = "data/resume.pdf"
RESUME_DOCX_REL = "data/resume.local.docx"
SIDECAR_REL = "data/setup.local.json"
JOBS_STATE_REL = "data/find_jobs.state.json"
JOBS_LOG_REL = "data/find_jobs.log"
PERSONA_MARKER = "Alex Rivera"

AUTH_CHOICES = ("citizen_or_pr", "authorized_now_sponsor_later", "needs_sponsorship")
CITIZENSHIP_CHOICES = ("us_citizen", "permanent_resident", "other")
SEEKING_CHOICES = ("internship", "new_grad")
# Optional voluntary self-identification (Setup, "Decline" by default and then not stored).
SELF_ID_KEYS = ("gender", "race_ethnicity", "hispanic_latino", "veteran_status", "disability_status")
SELF_ID_DECLINE = "Decline"
# Seniority words the lane always drops. "manager" is deliberately not here: it dropped
# product-manager titles for the product preset (the preset's own list adds what it needs).
BASE_EXCLUDE_TERMS = ("senior", "sr", "staff", "principal", "lead", "contract", "part-time")

# Answer keys (file key -> table key) the Profile form owns. Everything else is scrubbed or kept
# only if the student wrote it by hand.
_FILE_TO_SEMANTIC = {"earliest_start": "start_date"}
OWNED_ANSWER_KEYS = (
    "full_name", "first_name", "last_name", "preferred_name", "email", "phone", "location", "address_city",
    "address_state", "linkedin", "school", "degree", "field_of_study", "gpa", "earliest_start",
    "work_authorization", "sponsorship", "citizenship", *SELF_ID_KEYS,
)

STATES = {
    "alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR", "california": "CA",
    "colorado": "CO", "connecticut": "CT", "delaware": "DE", "district of columbia": "DC",
    "florida": "FL", "georgia": "GA", "hawaii": "HI", "idaho": "ID", "illinois": "IL",
    "indiana": "IN", "iowa": "IA", "kansas": "KS", "kentucky": "KY", "louisiana": "LA",
    "maine": "ME", "maryland": "MD", "massachusetts": "MA", "michigan": "MI", "minnesota": "MN",
    "mississippi": "MS", "missouri": "MO", "montana": "MT", "nebraska": "NE", "nevada": "NV",
    "new hampshire": "NH", "new jersey": "NJ", "new mexico": "NM", "new york": "NY",
    "north carolina": "NC", "north dakota": "ND", "ohio": "OH", "oklahoma": "OK", "oregon": "OR",
    "pennsylvania": "PA", "rhode island": "RI", "south carolina": "SC", "south dakota": "SD",
    "tennessee": "TN", "texas": "TX", "utah": "UT", "vermont": "VT", "virginia": "VA",
    "washington": "WA", "west virginia": "WV", "wisconsin": "WI", "wyoming": "WY",
}
MONTHS = (
    "January", "February", "March", "April", "May", "June", "July", "August", "September",
    "October", "November", "December",
)

_PROFILE_FIELDS = (
    "full_name", "preferred_name", "email", "phone", "city", "state", "school", "degree", "major", "grad_month",
    "grad_year", "gpa", "linkedin", "work_authorization", "citizenship", "earliest_start",
    *SELF_ID_KEYS,
)
_REQUIRED = (
    "full_name", "email", "phone", "city", "state", "school", "degree", "major", "grad_month",
    "grad_year", "work_authorization", "earliest_start",
)
_LABELS = {
    "full_name": "your full name", "email": "your email address", "phone": "your phone number",
    "city": "your city", "state": "your state", "school": "your school", "degree": "your degree",
    "major": "your major", "grad_month": "your graduation month", "grad_year": "your graduation year",
    "work_authorization": "your work authorization", "earliest_start": "when you can start",
}


class SetupInputError(Exception):
    """Field-level validation failure (HTTP 422 {"errors": {...}})."""

    def __init__(self, errors: dict[str, str]):
        super().__init__("; ".join(errors.values()))
        self.errors = errors


class SetupError(Exception):
    """A whole-request failure with a plain sentence (HTTP 400 or 409 {"error": ...})."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status


# --- small file helpers ---------------------------------------------------------------------


def _home() -> Path:
    return paths.home()


def _one_line(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def _toml_string(value: str) -> str:
    return json.dumps(_one_line(value), ensure_ascii=False)


def _toml_list(values: list[str]) -> str:
    return json.dumps([_one_line(v) for v in values if _one_line(v)], ensure_ascii=False)


def _write_atomic(path: Path, data: bytes | str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data.encode("utf-8") if isinstance(data, str) else data)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _sidecar() -> dict:
    return _read_json(_home() / SIDECAR_REL)


def _write_sidecar(**changes: object) -> None:
    data = _sidecar()
    data.update(changes)
    _write_atomic(_home() / SIDECAR_REL, json.dumps(data, indent=2))


# --- TOML text edits (comments survive; every result is parse-checked) ----------------------

_HEADER = re.compile(r"(?m)^\s*\[")


def set_top_key(text: str, key: str, rendered: str) -> str:
    from jobhunt.setup_wizard import set_toml_key

    return set_toml_key(text, key, rendered)


def remove_top_key(text: str, key: str) -> str:
    header = _HEADER.search(text)
    cut = header.start() if header else len(text)
    head = re.sub(r"(?m)^" + re.escape(key) + r"\s*=.*\n?", "", text[:cut])
    return head + text[cut:]


def _table_span(lines: list[str], header: str) -> tuple[int, int] | None:
    """(index of the header line, index of the next header or end) for `[header]`."""
    start = next((i for i, ln in enumerate(lines) if ln.strip() == f"[{header}]"), None)
    if start is None:
        return None
    end = next((i for i in range(start + 1, len(lines)) if lines[i].lstrip().startswith("[")), len(lines))
    return start, end


def set_table_key(text: str, table: str, key: str, rendered: str) -> str:
    lines = text.split("\n")
    span = _table_span(lines, table)
    new = f"{key} = {rendered}"
    if span is None:
        body = text.rstrip("\n")
        return f"{body}\n\n[{table}]\n{new}\n"
    start, end = span
    pattern = re.compile(r"^" + re.escape(key) + r"\s*=")
    for i in range(start + 1, end):
        if pattern.match(lines[i]):
            tail = re.search(r"\s+#.*$", lines[i])  # keep the line's own trailing comment
            lines[i] = new + (tail.group(0) if tail else "")
            return "\n".join(lines)
    last = start
    for i in range(start + 1, end):
        stripped = lines[i].strip()
        if stripped and not stripped.startswith("#"):
            last = i
    lines.insert(last + 1, new)
    return "\n".join(lines)


def remove_table_key(text: str, table: str, key: str) -> str:
    lines = text.split("\n")
    span = _table_span(lines, table)
    if span is None:
        return text
    start, end = span
    pattern = re.compile(r"^" + re.escape(key) + r"\s*=")
    keep = [ln for i, ln in enumerate(lines) if not (start < i < end and pattern.match(ln))]
    return "\n".join(keep)


def replace_city_tiers(text: str, cities: list[str]) -> str:
    """Drop every [[city_tiers]] block and write one tier-1 block for `cities` (none for an empty
    list: only remote postings then pass the location check)."""
    lines = text.split("\n")
    out: list[str] = []
    insert_at: int | None = None
    i = 0
    while i < len(lines):
        if lines[i].strip() == "[[city_tiers]]":
            j = i + 1
            while j < len(lines) and not lines[j].lstrip().startswith("["):
                j += 1
            k = j
            while k > i + 1 and (not lines[k - 1].strip() or lines[k - 1].lstrip().startswith("#")):
                k -= 1  # comments after the block belong to whatever follows it
            if insert_at is None:
                insert_at = len(out)
            i = k
            continue
        out.append(lines[i])
        i += 1
    if cities:
        block = ["[[city_tiers]]", "tier = 1", f"cities = {_toml_list(cities)}", ""]
        if insert_at is None:
            insert_at = next((n for n, ln in enumerate(out) if ln.lstrip().startswith("[")), len(out))
        out[insert_at:insert_at] = block
    return "\n".join(out)


def _edit_prefs(edit) -> None:
    from jobhunt import eligibility

    path = _home() / PREFS_REL
    text = edit(path.read_text(encoding="utf-8"))
    tomllib.loads(text)  # never write a file that no longer parses
    _write_atomic(path, text)
    eligibility.user_preferences.cache_clear()


# --- templates and the example persona --------------------------------------------------------


def _template_answers() -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    for raw in paths.resource("data/answers.local.template.md").read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line and not line.startswith("#") and ":" in line:
            key, _, value = line.partition(":")
            pairs.append((key.strip(), value.strip()))
    return pairs


def _template_prefs() -> dict:
    return tomllib.loads(paths.resource("data/search-preferences.template.toml").read_text(encoding="utf-8"))


_PERSONA_TOP_KEYS = ("candidate_name", "contact_email", "office_city_order", "home_metro", "home_state", "target_start")


def ensure_files() -> None:
    """Create the local answers and preferences files from the templates when they are missing.
    Never the example resume or master: a student must not end up with the example person's."""
    home = _home()
    for src, dst in (
        ("data/answers.local.template.md", ANSWERS_REL),
        ("data/search-preferences.template.toml", PREFS_REL),
    ):
        target = home / dst
        if not target.exists():
            _write_atomic(target, paths.resource(src).read_bytes())


def _scrub_identity(conn: sqlite3.Connection) -> None:
    """Anything carrying the example person's name or address, whatever its key."""
    from jobhunt.apply_assist import profile_store

    for semantic, value in list(profile_store.get_answers(conn).items()):
        if PERSONA_MARKER.lower() in str(value).lower() or "alex.rivera" in str(value).lower():
            profile_store.delete_answer(conn, semantic)


def scrub_example_persona(conn: sqlite3.Connection) -> None:
    """Run once per home. The template's generic values (country, relocate, over 18) equal real
    students' answers, so after the first scrub the sidecar records `persona_scrubbed` and later
    saves leave answers alone. Installs without the flag whose answers file no longer names the
    example person were scrubbed long ago: only the identity pass runs, then the flag is set."""
    if _sidecar().get("persona_scrubbed"):
        return
    answers_path = _home() / ANSWERS_REL
    try:
        text = answers_path.read_text(encoding="utf-8")
    except OSError:
        text = ""
    if text and PERSONA_MARKER not in text:
        _scrub_identity(conn)
    else:
        _scrub_generic_persona(conn)
        _scrub_identity(conn)
    _write_sidecar(persona_scrubbed=True)


def _scrub_generic_persona(conn: sqlite3.Connection) -> None:
    """Remove every value that still equals the template's example person, from the answers file,
    the preferences file and the application_answers table. Values the student wrote or edited by
    hand differ from the template and stay. [FILL] placeholders stay in the file (they are blanks)."""
    home = _home()
    template = dict(_template_answers())
    answers_path = home / ANSWERS_REL
    kept: list[str] = []
    for raw in answers_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line and not line.startswith("#") and ":" in line:
            key, _, value = line.partition(":")
            tv = template.get(key.strip())
            if tv is not None and value.strip() == tv and not tv.startswith("[FILL"):
                continue
        kept.append(raw)
    _write_atomic(answers_path, "\n".join(kept) + "\n")

    tpl = _template_prefs()
    tpl_standing = tpl.get("standing_answers", {})

    def scrub(text: str) -> str:
        cur = tomllib.loads(text)
        for key in _PERSONA_TOP_KEYS:
            if key in cur and cur[key] == tpl.get(key):
                text = remove_top_key(text, key)
        for key, value in cur.get("standing_answers", {}).items():
            if tpl_standing.get(key) == value:
                text = remove_table_key(text, "standing_answers", key)
        if cur.get("city_tiers") == tpl.get("city_tiers"):
            text = replace_city_tiers(text, [])
        return text

    _edit_prefs(scrub)

    from jobhunt.apply_assist import profile_store

    existing = profile_store.get_answers(conn)
    for key, value in template.items():
        semantic = _FILE_TO_SEMANTIC.get(key, key)
        if value.startswith("[FILL"):
            continue
        if existing.get(semantic) == value:
            profile_store.delete_answer(conn, semantic)


# --- reading the current setup ----------------------------------------------------------------


def _read_answers() -> dict[str, str]:
    """The answers file as key -> value, with [FILL] blanks and untouched template values dropped."""
    path = _home() / ANSWERS_REL
    if not path.is_file():
        return {}
    template = dict(_template_answers())
    out: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or ":" not in line:
            continue
        key, _, value = line.partition(":")
        key, value = key.strip(), value.strip()
        if value.startswith("[FILL") or not value or template.get(key) == value:
            continue
        out[key] = value
    return out


def _read_prefs() -> dict:
    path = _home() / PREFS_REL
    if not path.is_file():
        return {}
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError:
        return {}


def _auth_from_answers(answers: dict[str, str]) -> str:
    authorized, sponsor = answers.get("work_authorization", ""), answers.get("sponsorship", "")
    if authorized == "Yes" and sponsor == "No":
        return "citizen_or_pr"
    if authorized == "Yes" and sponsor == "Yes":
        return "authorized_now_sponsor_later"
    if authorized == "No" and sponsor == "Yes":
        return "needs_sponsorship"
    return ""


def read_profile() -> dict:
    answers = _read_answers()
    side = _sidecar()
    city, _, state = answers.get("location", "").rpartition(",")
    if not city:
        city, state = answers.get("location", ""), ""
    return {
        "full_name": answers.get("full_name", ""),
        "preferred_name": answers.get("preferred_name", ""),
        "email": answers.get("email", ""),
        "phone": answers.get("phone", ""),
        "city": city.strip(),
        "state": state.strip(),
        "school": answers.get("school", ""),
        "degree": answers.get("degree", ""),
        "major": answers.get("field_of_study", ""),
        "grad_month": side.get("grad_month") if isinstance(side.get("grad_month"), int) else None,
        "grad_year": side.get("grad_year") if isinstance(side.get("grad_year"), int) else None,
        "gpa": answers.get("gpa", ""),
        "linkedin": answers.get("linkedin", ""),
        "work_authorization": _auth_from_answers(answers),
        "citizenship": answers.get("citizenship", "") if answers.get("citizenship") in CITIZENSHIP_CHOICES else "",
        "earliest_start": answers.get("earliest_start", ""),
        **{k: _self_id_choice(k, answers.get(k, "")) for k in SELF_ID_KEYS},
    }


def _self_id_choice(key: str, value: str) -> str:
    """The stored choice for a self-identification key, or "Decline" when none is stored."""
    for choice in self_id.CHOICES[key]:
        if value.casefold() == choice.casefold():
            return choice
    return SELF_ID_DECLINE


def _read_terms(prefs: dict) -> list[str]:
    """The chosen internship terms; [] means every term."""
    try:
        return list(terms_filter.load_terms(prefs.get("terms")))
    except ValueError:
        return []


def read_search() -> dict:
    prefs = _read_prefs()
    raw_ids = prefs.get("fields")
    if not isinstance(raw_ids, list):
        raw_ids = [prefs.get("field")]  # an older file: the single `field`
    field_ids = [f for f in dict.fromkeys(raw_ids) if isinstance(f, str) and f in fields.PRESETS]
    seeking = prefs.get("seeking", [])
    seeking = [seeking] if isinstance(seeking, str) else [s for s in seeking if s in SEEKING_CHOICES]
    locations: list[dict] = []
    if prefs.get("city_tiers") != _template_prefs().get("city_tiers"):  # the template's are not the student's
        for tier in prefs.get("city_tiers", []):
            for city in tier.get("cities", []):
                if isinstance(city, str):
                    locations.append({"city": city.title(), "state": ""})
    side_locations = _sidecar().get("locations")
    if isinstance(side_locations, list):
        locations = [
            {"city": str(x.get("city", "")), "state": str(x.get("state", ""))}
            for x in side_locations
            if isinstance(x, dict)
        ]
    return {
        "field": field_ids[0] if field_ids else "",
        "fields": field_ids,
        "seeking": seeking,
        "locations": locations,
        "remote_ok": bool(prefs.get("allow_us_remote", True)),
        "terms": _read_terms(prefs),
    }


def _ai_found() -> bool:
    from jobhunt.connectors import claude_cli

    return claude_cli.cli_found()


def read_resume() -> dict:
    home = _home()
    pdf = home / RESUME_PDF_REL
    present = pdf.is_file()
    side = _sidecar().get("resume", {})
    side = side if isinstance(side, dict) else {}
    ai = _ai_found()
    mode = _read_prefs().get("resume", {}).get("mode")
    if mode not in ("base", "tailor"):
        mode = "tailor" if ai else "base"
    uploaded = side.get("uploaded_at", "")
    if present and not uploaded:
        uploaded = datetime.fromtimestamp(pdf.stat().st_mtime, UTC).isoformat()
    return {
        "present": present,
        "filename": (side.get("filename") or "resume.pdf") if present else "",
        "uploaded_at": uploaded if present else "",
        "mode": mode,
        "ai_found": ai,
    }


# --- find-jobs job ----------------------------------------------------------------------------

_PROC: subprocess.Popen | None = None
_STEPS = (("seed", "loading the company list"), ("harvest", "gathering job postings"), ("score", "scoring them against your search"))
_FAIL_MESSAGES = {
    "seed": "We could not load the starter company list. Try again in a minute.",
    "harvest": "We could not finish gathering job postings. Check your internet connection and try again.",
    "score": "We found postings but could not score them. Try again in a minute.",
}


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _read_job() -> dict:
    return _read_json(_home() / JOBS_STATE_REL)


def _write_job(**changes: object) -> dict:
    data = _read_job()
    data.update(changes)
    _write_atomic(_home() / JOBS_STATE_REL, json.dumps(data, indent=2))
    return data


def _counts(conn: sqlite3.Connection) -> tuple[int, int]:
    found = conn.execute("SELECT COUNT(*) FROM postings").fetchone()[0]
    version = conn.execute("SELECT MAX(rubric_version) FROM scores").fetchone()[0]
    if version is None:
        return found, 0
    matched = conn.execute(
        """SELECT COUNT(DISTINCT s.posting_id) FROM scores s JOIN postings p ON p.id = s.posting_id
           WHERE s.rubric_version = ? AND s.excluded = 0 AND p.status = 'active'""",
        (version,),
    ).fetchone()[0]
    return found, matched


def _done_message(conn: sqlite3.Connection) -> str:
    found, matched = _counts(conn)
    return f"Found {found} postings and {matched} look like a fit."


def _refresh_job(conn: sqlite3.Connection) -> dict:
    """Current job record; settles a job whose process ended without recording its own result."""
    job = _read_job()
    if job.get("state") != "running":
        return job
    if _PROC is not None:
        code = _PROC.poll()
        if code is None:
            return job
        job = _read_job()
        if job.get("state") == "running":
            if code == 0:
                return _write_job(state="done", finished_at=_now(), message=_done_message(conn))
            return _write_job(
                state="failed",
                finished_at=_now(),
                message=_FAIL_MESSAGES.get(str(job.get("stage")), "The job search stopped before it finished. Try again."),
            )
        return job
    pid = job.get("pid")
    if isinstance(pid, int) and procutil.pid_alive(pid):
        return job
    return _write_job(state="failed", finished_at=_now(), message="The job search stopped before it finished. Try again.")


def read_jobs(conn: sqlite3.Connection) -> dict:
    job = _refresh_job(conn)
    found, matched = _counts(conn)
    state = job.get("state") if job.get("state") in ("running", "done", "failed") else "idle"
    return {
        "state": state,
        "message": str(job.get("message", "")),
        "found": found,
        "matched": matched,
        "started_at": str(job.get("started_at", "")),
        "finished_at": str(job.get("finished_at", "")),
    }


def start_find_jobs(conn: sqlite3.Connection) -> dict:
    global _PROC
    if _refresh_job(conn).get("state") == "running":
        raise SetupError("A job search is already running. Give it a few minutes.", 409)
    from jobhunt import autopilot_state

    if autopilot_state.run_busy(conn):
        raise SetupError("Autopilot is running. Wait for it to finish before searching.", 409)
    search = read_search()
    if not search["fields"] or not search["seeking"]:
        raise SetupError("Choose your field and what you are looking for before searching.", 400)
    home = _home()
    env = {**os.environ, "JOBHUNT_HOME": str(home), "PYTHONUNBUFFERED": "1"}
    log = home / JOBS_LOG_REL
    log.parent.mkdir(parents=True, exist_ok=True)
    with open(log, "w", encoding="utf-8") as handle:
        _PROC = subprocess.Popen(
            [sys.executable, "-u", "-m", "jobhunt.setup_state"],
            cwd=str(home),
            env=env,
            stdout=handle,
            stderr=subprocess.STDOUT,
            start_new_session=os.name != "nt",
        )
    _write_job(
        state="running", pid=_PROC.pid, stage="seed", started_at=_now(), finished_at="",
        message="Step 1 of 3: loading the company list.",
    )
    return get_state(conn)


def _run_pipeline() -> int:
    """Child process: seed, harvest, score, recording progress and the result in the state file."""
    from jobhunt import db as db_module

    home = _home()
    env = {**os.environ, "JOBHUNT_HOME": str(home)}
    for number, (step, doing) in enumerate(_STEPS, start=1):
        _write_job(stage=step, message=f"Step {number} of 3: {doing}.")
        command = [sys.executable, "-u", "-m", "jobhunt", step]
        limit = os.environ.get("JOBHUNT_FIND_JOBS_LIMIT_BOARDS", "").strip()
        if step == "harvest" and limit.isdigit() and int(limit) > 0:
            command += ["--limit-boards", limit]  # for CI: a small, fast search
        code = subprocess.run(command, cwd=str(home), env=env).returncode
        if code != 0:
            _write_job(state="failed", finished_at=_now(), message=_FAIL_MESSAGES[step])
            return 1
    conn = db_module.connect(home / "data" / "jobhunt.db")
    try:
        _write_job(state="done", finished_at=_now(), message=_done_message(conn))
    finally:
        conn.close()
    return 0


# --- state ------------------------------------------------------------------------------------


def get_state(conn: sqlite3.Connection) -> dict:
    profile = read_profile()
    resume = read_resume()
    search = read_search()
    jobs = read_jobs(conn)
    steps = {
        "profile": all(profile[k] not in ("", None) for k in _REQUIRED),
        "resume": resume["present"],
        "search": bool(search["fields"] and search["seeking"]),
        "jobs": jobs["state"] == "done",
    }
    return {
        "steps": steps,
        "complete": steps["profile"] and steps["resume"] and steps["search"],
        "profile": profile,
        "resume": resume,
        "search": search,
        "fields": [{"id": fid, "label": label} for fid, label in fields.list_presets()],
        "jobs": jobs,
        "cover_letter": read_cover_letter(),
    }


# --- saving the profile -----------------------------------------------------------------------


def _text(payload: dict, key: str, errors: dict[str, str], limit: int = 200) -> str:
    value = payload.get(key)
    if value is None:
        return ""
    if not isinstance(value, str):
        errors[key] = "This needs to be text."
        return ""
    value = _one_line(value)
    if len(value) > limit:
        errors[key] = f"This is too long (up to {limit} characters)."
        return ""
    return value


def validate_profile(payload: object) -> dict:
    if not isinstance(payload, dict):
        raise SetupInputError({"profile": "Send the profile as a set of named fields."})
    errors: dict[str, str] = {}
    p = {k: _text(payload, k, errors) for k in _PROFILE_FIELDS if k not in ("grad_month", "grad_year")}
    for key in _REQUIRED:
        if key in ("grad_month", "grad_year"):
            continue
        if not p.get(key) and key not in errors:
            errors[key] = f"Please enter {_LABELS[key]}."
    if p["email"] and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]{2,}", p["email"]):
        errors["email"] = "That does not look like an email address."
    if p["phone"] and len(re.sub(r"\D", "", p["phone"])) < 7:
        errors["phone"] = "Please enter a phone number with at least 7 digits."
    if p["state"]:
        code = STATES.get(p["state"].lower(), p["state"].upper())
        if re.fullmatch(r"[A-Z]{2}", code):
            p["state"] = code
        else:
            errors["state"] = "Use the two-letter state code, like GA."
    for key, lo, hi, msg in (
        ("grad_month", 1, 12, "Pick your graduation month."),
        ("grad_year", 1990, 2100, "Enter your graduation year, like 2027."),
    ):
        value = payload.get(key)
        if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
            errors[key] = msg
        else:
            p[key] = value
    if p["work_authorization"] and p["work_authorization"] not in AUTH_CHOICES:
        errors["work_authorization"] = "Pick one of the work authorization choices."
    if p["citizenship"] and p["citizenship"] not in CITIZENSHIP_CHOICES:
        errors["citizenship"] = "Pick one of the citizenship choices."
    if p["work_authorization"] != "citizen_or_pr":
        p["citizenship"] = ""  # only asked of a citizen or permanent resident
    for key in SELF_ID_KEYS:
        # A missing or blank value is Decline (older clients never send these).
        p[key] = p[key] or SELF_ID_DECLINE
        if p[key] != SELF_ID_DECLINE and p[key] not in self_id.CHOICES[key]:
            errors[key] = "Pick one of the choices, or Decline."
    if p["race_ethnicity"] == "Hispanic or Latino" and p["hispanic_latino"] == "No":
        errors["hispanic_latino"] = "This disagrees with the race or ethnicity you chose."
    if p["gpa"]:
        try:
            ok = 0 <= float(p["gpa"]) <= 5
        except ValueError:
            ok = False
        if not ok:
            errors["gpa"] = "Enter your GPA as a number like 3.4, or leave it blank."
    if p["linkedin"]:
        if "linkedin.com/" not in p["linkedin"].lower():
            errors["linkedin"] = "Paste the full link to your LinkedIn profile, or leave it blank."
        elif not re.match(r"https?://", p["linkedin"], re.I):
            p["linkedin"] = "https://" + p["linkedin"]
    if errors:
        raise SetupInputError(errors)
    return p


def _iso_date(value: str) -> date | None:
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _education_text(p: dict) -> str:
    grad = date(p["grad_year"], p["grad_month"], 1)
    when = f"{MONTHS[p['grad_month'] - 1]} {p['grad_year']}"
    status = "expected" if grad >= date.today().replace(day=1) else "graduated"
    return f"{p['school']} ({p['degree']} in {p['major']}, {status} {when})"


def _write_stub_files(p: dict) -> None:
    """PROFILE.md and the facts file hold only what the student gave. The tool falls back to the
    example person's PROFILE when the file is missing, and the facts file is the only source the
    drafter may quote, so both are written from the form."""
    home = _home()
    education = _education_text(p)
    gpa = f"- GPA: {p['gpa']}\n" if p["gpa"] else ""
    profile_md = (
        f"# {p['full_name']}\n\n"
        f"{p['city']}, {p['state']} | {p['email']} | {p['phone']}\n\n"
        f"## Education\n\n- {education}\n{gpa}"
        "\nAdd more about yourself here if you like; this file is only a short summary.\n"
    )
    facts_md = (
        "# Facts file\n\n"
        "Written by the browser setup from what you entered. Only what is written here may be\n"
        "claimed in a drafted answer. Add real facts below as you go; never add anything untrue.\n\n"
        f"## Education\n\n{education}. {('GPA ' + p['gpa'] + '.') if p['gpa'] else ''}\n"
    )
    for rel, body in ((PROFILE_REL, profile_md), (FACTS_REL, facts_md)):
        path = home / rel
        existing = path.read_text(encoding="utf-8") if path.is_file() else ""
        if not existing or PERSONA_MARKER in existing or _sidecar().get("stub_" + rel) == existing:
            _write_atomic(path, body)
            _write_sidecar(**{"stub_" + rel: body})


def save_profile(conn: sqlite3.Connection, payload: object) -> dict:
    from jobhunt.apply_assist import profile_store
    from jobhunt.setup_wizard import set_answer_line

    p = validate_profile(payload)
    ensure_files()
    scrub_example_persona(conn)

    first, _, last = p["full_name"].rpartition(" ")
    if not first:
        first, last = last, ""
    location = f"{p['city']}, {p['state']}"
    auth = p["work_authorization"]
    owned: dict[str, str] = {
        "full_name": p["full_name"], "first_name": first, "last_name": last,
        "preferred_name": p["preferred_name"],
        "email": p["email"], "phone": p["phone"], "location": location,
        "address_city": p["city"], "address_state": p["state"], "linkedin": p["linkedin"],
        "school": p["school"], "degree": p["degree"], "field_of_study": p["major"],
        "gpa": p["gpa"], "earliest_start": p["earliest_start"],
        "work_authorization": "No" if auth == "needs_sponsorship" else "Yes",
        "sponsorship": "No" if auth == "citizen_or_pr" else "Yes",
        "citizenship": p["citizenship"],
        **{k: "" if p[k] == SELF_ID_DECLINE else p[k] for k in SELF_ID_KEYS},
    }
    answers_path = _home() / ANSWERS_REL
    text = answers_path.read_text(encoding="utf-8")
    for key in OWNED_ANSWER_KEYS:
        if owned.get(key):
            text = set_answer_line(text, key, owned[key])
        else:
            text = re.sub(r"(?m)^" + re.escape(key) + r"\s*:.*\n?", "", text)
        semantic = _FILE_TO_SEMANTIC.get(key, key)
        if owned.get(key):
            profile_store.set_answer(conn, semantic, owned[key])
        else:
            profile_store.delete_answer(conn, semantic)
    _write_atomic(answers_path, text)

    start = _iso_date(p["earliest_start"])
    education = _education_text(p)

    def edit(t: str) -> str:
        t = t.replace("Alex_Rivera_Resume.pdf", "First_Last_Resume.pdf")  # example in a comment
        t = set_top_key(t, "candidate_name", _toml_string(p["full_name"]))
        t = set_top_key(t, "contact_email", _toml_string(p["email"]))
        t = set_top_key(t, "target_start", _toml_string(p["earliest_start"]))
        t = set_top_key(t, "home_state", _toml_string(p["state"].lower()))
        t = set_top_key(t, "home_metro", _toml_list([p["city"].lower()]))
        t = set_top_key(t, "office_city_order", _toml_list([p["city"]]))
        t = set_top_key(t, "sponsorship_status", _toml_string("not_required" if auth == "citizen_or_pr" else "required"))
        t = set_table_key(t, "standing_answers", "school", _toml_string(p["school"]))
        t = set_table_key(t, "standing_answers", "education_text", _toml_string(education))
        t = set_table_key(t, "standing_answers", "graduation", _toml_string(f"{p['grad_year']:04d}-{p['grad_month']:02d}"))
        level = degree_level_of(p["degree"])
        if level:
            t = set_table_key(t, "standing_answers", "degree_level", _toml_string(level))
        else:
            t = remove_table_key(t, "standing_answers", "degree_level")
        if start:
            t = set_table_key(t, "standing_answers", "earliest_start", start.isoformat())
        else:
            t = remove_table_key(t, "standing_answers", "earliest_start")
        return t

    _edit_prefs(edit)
    _write_stub_files(p)
    _write_sidecar(grad_month=p["grad_month"], grad_year=p["grad_year"])
    return get_state(conn)


# --- resume -----------------------------------------------------------------------------------


def _display_name(filename: str) -> str:
    name = re.split(r"[\\/]", filename or "")[-1]
    name = re.sub(r"[\x00-\x1f\x7f]", "", name).strip()
    return name[:120] or "resume"


def _is_docx(data: bytes) -> bool:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            info = zf.getinfo("word/document.xml")
            return info.file_size < 50 * 1024 * 1024
    except (zipfile.BadZipFile, KeyError, ValueError):
        return False


def save_resume(conn: sqlite3.Connection, filename: str, data: bytes) -> dict:
    from jobhunt import lifecycle

    if not data:
        raise SetupError("That file is empty. Choose your resume as a PDF or a Word (.docx) file.")
    if len(data) > MAX_RESUME_BYTES:
        raise SetupError("That file is bigger than 5 MB. Save a smaller PDF and try again.")
    if data.startswith(b"%PDF-"):
        kind = "pdf"
    elif _is_docx(data):
        kind = "docx"
    else:
        raise SetupError("Please upload your resume as a PDF or a Word (.docx) file.")

    ensure_files()
    home = _home()
    docx_path = home / RESUME_DOCX_REL
    previous_kind = _sidecar().get("resume", {}).get("kind") if isinstance(_sidecar().get("resume"), dict) else None
    if kind == "pdf":
        pdf_bytes = data
    else:
        from jobhunt.resume import docx_resume

        with tempfile.TemporaryDirectory(dir=home / "data") as tmp:
            source = Path(tmp) / "resume.docx"
            source.write_bytes(data)
            try:
                made = docx_resume.docx_to_pdf(source, Path(tmp) / "out")
                pdf_bytes = Path(made).read_bytes()
            except Exception as exc:  # converter errors vary (LibreOffice, Word, Chrome)
                raise SetupError(
                    "We could not turn that Word file into a PDF. Save it as a PDF from Word and upload that instead."
                ) from exc
        if not pdf_bytes.startswith(b"%PDF-"):
            raise SetupError("We could not turn that Word file into a PDF. Save it as a PDF from Word and upload that instead.")
        _write_atomic(docx_path, data)
    _write_atomic(home / RESUME_PDF_REL, pdf_bytes)
    if kind == "pdf" and previous_kind == "docx":
        docx_path.unlink(missing_ok=True)  # the old Word copy is no longer this resume

    lifecycle.register_base_resume(conn, RESUME_PDF_REL)

    def edit(t: str) -> str:
        t = set_table_key(t, "resume", "base_pdf", _toml_string(RESUME_PDF_REL))
        # Always start without AI: tailoring needs a structured master resume that setup does
        # not build yet, so it is an opt-in, never switched on by an upload.
        return set_table_key(t, "resume", "mode", _toml_string("base"))

    _edit_prefs(edit)
    _write_sidecar(resume={"filename": _display_name(filename), "uploaded_at": _now(), "kind": kind})
    return get_state(conn)


# --- search -----------------------------------------------------------------------------------


def validate_search(payload: object) -> dict:
    if not isinstance(payload, dict):
        raise SetupInputError({"search": "Send the search as a set of named fields."})
    errors: dict[str, str] = {}
    raw_fields = payload.get("fields")
    if raw_fields is None:
        raw_fields = [payload.get("field")]  # the older single-field shape
    field_ids: list[str] = []
    if (
        not isinstance(raw_fields, list)
        or not raw_fields
        or not all(isinstance(f, str) and f in fields.PRESETS for f in raw_fields)
    ):
        errors["field"] = "Pick your field from the list."
    else:
        field_ids = list(dict.fromkeys(raw_fields))
        if len(field_ids) > fields.MAX_FIELDS:
            errors["field"] = f"Pick at most {fields.MAX_FIELDS} fields."
    seeking = payload.get("seeking")
    if (
        not isinstance(seeking, list)
        or not seeking
        or not all(isinstance(s, str) and s in SEEKING_CHOICES for s in seeking)
    ):
        errors["seeking"] = "Choose internships, new-grad jobs, or both."
    locations: list[dict] = []
    raw = payload.get("locations", [])
    if not isinstance(raw, list):
        errors["locations"] = "Locations must be a list of cities."
    else:
        for item in raw:
            city = _one_line(str(item.get("city", ""))) if isinstance(item, dict) else ""
            state = _one_line(str(item.get("state", ""))) if isinstance(item, dict) else ""
            if not city or len(city) > 80 or len(state) > 30:
                errors["locations"] = "Each location needs a city name."
                break
            locations.append({"city": city, "state": STATES.get(state.lower(), state.upper()) if state else ""})
    terms: list[str] = []
    raw_terms = payload.get("terms", [])
    if not isinstance(raw_terms, list) or not all(
        isinstance(t, str) and t in terms_filter.TERM_CHOICES for t in raw_terms
    ):
        errors["terms"] = "Pick from summer, fall, spring and winter."
    else:
        terms = list(terms_filter.load_terms(raw_terms))
    remote = payload.get("remote_ok", True)
    if not isinstance(remote, bool):
        errors["remote_ok"] = "Choose yes or no for remote jobs."
    if errors:
        raise SetupInputError(errors)
    return {"field": field_ids[0], "fields": field_ids, "seeking": list(dict.fromkeys(seeking)), "locations": locations, "remote_ok": remote,
            "terms": terms}


def save_search(conn: sqlite3.Connection, payload: object) -> dict:
    s = validate_search(payload)
    ensure_files()
    scrub_example_persona(conn)
    presets = [fields.get(fid) for fid in s["fields"]]
    include = list(dict.fromkeys(t for p in presets for t in p.include_title_terms))
    # A title is dropped only when every chosen field would drop it, so one field's exclusions
    # never hide another field's postings.
    shared_exclude = [t for t in presets[0].exclude_title_terms
                      if all(t in p.exclude_title_terms for p in presets[1:])]
    exclude = list(dict.fromkeys([*BASE_EXCLUDE_TERMS, *shared_exclude]))
    cities = list(dict.fromkeys(loc["city"].lower() for loc in s["locations"]))

    def edit(t: str) -> str:
        t = set_top_key(t, "field", _toml_string(s["field"]))
        t = set_top_key(t, "fields", _toml_list(s["fields"]))
        t = set_top_key(t, "seeking", _toml_list(s["seeking"]))
        t = set_top_key(t, "allow_us_remote", "true" if s["remote_ok"] else "false")
        t = set_top_key(t, "terms", _toml_list(s["terms"])) if s["terms"] else remove_top_key(t, "terms")
        t = replace_city_tiers(t, cities)
        # No cities named means anywhere in the U.S., not remote-only.
        t = set_top_key(t, "anywhere_in_us", "false" if cities else "true")
        t = set_table_key(t, "lane", "include_title_terms", _toml_list(include))
        t = set_table_key(t, "lane", "exclude_title_terms", _toml_list(exclude))
        return t

    _edit_prefs(edit)
    _write_sidecar(locations=s["locations"])
    return get_state(conn)


# --- the optional cover letter (apply_assist/cover_template.py) ----------------------------------


def read_cover_letter() -> dict:
    """The student's own letter text and the switch for attaching it. Never a step of setup:
    it is optional and off by default."""
    config = cover_template.read_config()
    return {
        "template": config.template,
        "attach": config.attach,
        "placeholders": list(cover_template.PLACEHOLDERS),
        "max_chars": cover_template.MAX_TEMPLATE_CHARS,
    }


def _clean_letter(text: str) -> str:
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    return "\n".join(line.rstrip() for line in lines).strip()


def preview_cover_letter(payload: object) -> dict:
    """The letter rendered for a sample posting, or why it cannot be made. Saves nothing."""
    template = payload.get("template") if isinstance(payload, dict) else None
    if not isinstance(template, str):
        raise SetupInputError({"template": "This needs to be text."})
    name = str(read_profile().get("full_name") or "")
    return cover_template.preview(_clean_letter(template), name)


def save_cover_letter(conn: sqlite3.Connection, payload: object) -> dict:
    if not isinstance(payload, dict):
        raise SetupInputError({"template": "Send the letter as text."})
    template, attach = payload.get("template", ""), payload.get("attach", False)
    errors: dict[str, str] = {}
    if not isinstance(template, str):
        errors["template"] = "This needs to be text."
        template = ""
    if not isinstance(attach, bool):
        errors["attach"] = "This needs to be on or off."
        attach = False
    template = _clean_letter(template)
    if template and "template" not in errors:
        shown = cover_template.preview(template, str(read_profile().get("full_name") or ""))
        if not shown["ok"]:
            errors["template"] = shown["error"]
    if attach and not template and "template" not in errors:
        errors["attach"] = "Write your letter first, then turn this on."
    if errors:
        raise SetupInputError(errors)
    _write_sidecar(cover_letter={"template": template, "attach": attach})
    return get_state(conn)


if __name__ == "__main__":
    raise SystemExit(_run_pipeline())
