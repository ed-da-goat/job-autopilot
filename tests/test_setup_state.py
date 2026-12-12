"""Browser setup: profile, resume, search and find-jobs (jobhunt/setup_state.py)."""

from __future__ import annotations

import io
import json
import tomllib
import zipfile
from pathlib import Path

import pytest

from jobhunt import db as db_module
from jobhunt import paths, setup_state
from jobhunt.apply_assist import profile_store
from jobhunt.apply_assist.keys import SEMANTIC_KEYS

STUDENT = {
    "full_name": "Jordan Quill",
    "preferred_name": "",
    "email": "jordan.quill@mail.test",
    "phone": "614-555-0142",
    "city": "Columbus",
    "state": "OH",
    "school": "Lakeside Institute of Technology",
    "degree": "Bachelor of Science",
    "major": "Industrial Engineering",
    "grad_month": 5,
    "grad_year": 2027,
    "gpa": "",
    "linkedin": "",
    "work_authorization": "citizen_or_pr",
    "earliest_start": "2027-06-01",
}
PDF = b"%PDF-1.4\n%fake resume\n"


def make_docx(extra: bytes = b"<w:document/>") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("word/document.xml", extra)
    return buf.getvalue()


@pytest.fixture
def home(tmp_path, monkeypatch):
    root = tmp_path / "home"
    root.mkdir()
    monkeypatch.setenv("JOBHUNT_HOME", str(root))
    monkeypatch.setattr(setup_state, "_ai_found", lambda: False)
    monkeypatch.setattr(setup_state, "_PROC", None)
    return root


@pytest.fixture
def conn(home):
    c = db_module.connect(home / "data" / "jobhunt.db")
    yield c
    c.close()


def persona_tokens() -> set[str]:
    tokens = {
        "Alex Rivera", "Alex_Rivera", "alex.rivera", "Alex", "Rivera", "Example Co", "Example State",
        "Operations Analyst", "85000", "15000", "Alpharetta", "relocating to New York", "He/Him",
        "alex-rivera-example", "Computer Science", "Soccer and swimming", "Decline to self-identify",
        "Company careers page", "United States", "Atlanta, GA",
    }
    for _key, value in setup_state._template_answers():
        if not value.startswith("[FILL") and len(value) >= 6:
            tokens.add(value)
    for value in setup_state._template_prefs()["standing_answers"].values():
        if isinstance(value, str) and len(value) >= 6:
            tokens.add(value)
    return tokens


def all_text(home: Path, conn) -> dict[str, str]:
    found = {}
    for path in [p for p in home.rglob("*") if p.is_file() and p.suffix in (".md", ".toml", ".json")]:
        if path.name == "jobhunt.db":
            continue
        found[str(path.relative_to(home))] = path.read_text(encoding="utf-8")
    found["application_answers"] = json.dumps(profile_store.get_answers(conn))
    return found


def assert_no_persona(home: Path, conn) -> None:
    for where, text in all_text(home, conn).items():
        for token in persona_tokens():
            assert token.lower() not in text.lower(), f"{token!r} survived in {where}"


def test_persona_scrubbed_on_fresh_home(home, conn):
    state = setup_state.save_profile(conn, STUDENT)
    assert state["steps"]["profile"] is True
    assert_no_persona(home, conn)
    # What the student gave is there; nothing else is.
    answers = profile_store.get_answers(conn)
    assert answers["full_name"] == "Jordan Quill"
    assert answers["school"] == "Lakeside Institute of Technology"
    assert answers["start_date"] == "2027-06-01"
    assert answers["work_authorization"] == "Yes" and answers["sponsorship"] == "No"
    assert "gpa" not in answers and "linkedin" not in answers
    for unset in ("salary_expectation", "willing_to_relocate", "country", "how_heard", "pronouns"):
        assert unset not in answers
    prefs = tomllib.loads((home / setup_state.PREFS_REL).read_text(encoding="utf-8"))
    assert set(prefs["standing_answers"]) == {
        "earliest_start", "school", "education_text", "graduation", "degree_level",
    }
    assert not (home / "data" / "apply_packs").exists()
    assert not (home / setup_state.RESUME_DOCX_REL).exists()


def test_persona_scrubbed_after_a_template_init(home, conn):
    """A home that already ran `jobhunt init` (persona answers imported) is cleaned too."""
    setup_state.ensure_files()
    for key, value in setup_state._template_answers():
        semantic = setup_state._FILE_TO_SEMANTIC.get(key, key)
        if not value.startswith("[FILL") and semantic in SEMANTIC_KEYS:
            profile_store.set_answer(conn, semantic, value)
    (home / "PROFILE.md").write_text("# Alex Rivera\n", encoding="utf-8")
    (home / "data" / "facts.local.md").write_text("Alex Rivera facts", encoding="utf-8")
    assert profile_store.get_answers(conn)  # persona really is in the table
    setup_state.save_profile(conn, STUDENT)
    assert_no_persona(home, conn)


def test_generic_answers_survive_later_saves(home, conn):
    """Values equal to the template's generic ones (country, relocate) are the student's own once
    stored after the first save; later profile and search saves must not scrub them."""
    setup_state.save_profile(conn, STUDENT)
    assert json.loads((home / setup_state.SIDECAR_REL).read_text(encoding="utf-8"))["persona_scrubbed"] is True
    profile_store.set_answer(conn, "country", "United States")
    profile_store.set_answer(conn, "willing_to_relocate", "Yes")
    setup_state.save_profile(conn, STUDENT)
    setup_state.save_search(conn, {"field": "software", "seeking": ["new_grad"], "locations": [], "remote_ok": True})
    answers = profile_store.get_answers(conn)
    assert answers["country"] == "United States" and answers["willing_to_relocate"] == "Yes"


def test_flagless_install_without_persona_name_is_not_scrubbed(home, conn):
    """An older install: answers file already clean, no flag. Generic values stay; flag is set."""
    setup_state.save_profile(conn, STUDENT)
    sidecar = home / setup_state.SIDECAR_REL
    data = json.loads(sidecar.read_text(encoding="utf-8"))
    del data["persona_scrubbed"]
    sidecar.write_text(json.dumps(data), encoding="utf-8")
    profile_store.set_answer(conn, "country", "United States")
    setup_state.save_profile(conn, STUDENT)
    assert profile_store.get_answers(conn)["country"] == "United States"
    assert json.loads(sidecar.read_text(encoding="utf-8"))["persona_scrubbed"] is True


def test_identity_pass_removes_example_name_on_first_save(home, conn):
    setup_state.ensure_files()
    profile_store.set_answer(conn, "full_name", "Alex Rivera")
    setup_state.save_profile(conn, STUDENT)
    assert profile_store.get_answers(conn)["full_name"] == "Jordan Quill"


def test_hand_written_answers_are_kept(home, conn):
    setup_state.ensure_files()
    path = home / setup_state.ANSWERS_REL
    path.write_text(path.read_text(encoding="utf-8") + "github: https://github.com/jordanq\n", encoding="utf-8")
    setup_state.save_profile(conn, STUDENT)
    assert "github: https://github.com/jordanq" in path.read_text(encoding="utf-8")


def test_profile_validation_and_roundtrip(home, conn):
    with pytest.raises(setup_state.SetupInputError) as exc:
        setup_state.save_profile(conn, {**STUDENT, "email": "nope", "full_name": "", "grad_month": 13})
    assert set(exc.value.errors) == {"email", "full_name", "grad_month"}
    assert not (home / setup_state.ANSWERS_REL).exists()  # nothing written on a validation error
    state = setup_state.save_profile(
        conn, {**STUDENT, "gpa": "3.4", "linkedin": "linkedin.com/in/jordanq", "state": "Ohio",
               "work_authorization": "needs_sponsorship"},
    )
    p = state["profile"]
    assert (p["gpa"], p["linkedin"], p["state"]) == ("3.4", "https://linkedin.com/in/jordanq", "OH")
    assert p["work_authorization"] == "needs_sponsorship"
    assert (p["grad_month"], p["grad_year"]) == (5, 2027)
    answers = profile_store.get_answers(conn)
    assert answers["work_authorization"] == "No" and answers["sponsorship"] == "Yes"
    # Clearing GPA and LinkedIn removes them everywhere.
    setup_state.save_profile(conn, STUDENT)
    assert "gpa" not in profile_store.get_answers(conn)
    assert "gpa:" not in (home / setup_state.ANSWERS_REL).read_text(encoding="utf-8")


def test_non_iso_start_date_is_not_a_standing_answer(home, conn):
    setup_state.save_profile(conn, {**STUDENT, "earliest_start": "June 2027"})
    prefs = tomllib.loads((home / setup_state.PREFS_REL).read_text(encoding="utf-8"))
    assert "earliest_start" not in prefs["standing_answers"]


def test_get_state_before_anything_is_empty(home, conn):
    state = setup_state.get_state(conn)
    assert state["complete"] is False
    assert state["profile"]["full_name"] == "" and state["profile"]["grad_month"] is None
    assert state["resume"]["present"] is False
    assert state["jobs"]["state"] == "idle"
    assert {"id": "industrial", "label": "Industrial engineering, supply chain and operations"} in state["fields"]
    assert not (home / "data" / "answers.local.md").exists()  # reading never writes


# --- resume -----------------------------------------------------------------------------------


def test_pdf_saved_under_a_fixed_name(home, conn):
    state = setup_state.save_resume(conn, "../../evil/My Resume.pdf", PDF)
    assert (home / "data" / "resume.pdf").read_bytes() == PDF
    assert state["resume"]["present"] and state["resume"]["filename"] == "My Resume.pdf"
    assert state["resume"]["mode"] == "base"
    prefs = tomllib.loads((home / setup_state.PREFS_REL).read_text(encoding="utf-8"))
    assert prefs["resume"] == {"base_pdf": "data/resume.pdf", "mode": "base"}
    row = conn.execute("SELECT * FROM resume_variants WHERE path = 'data/resume.pdf'").fetchone()
    assert row is not None and row["reviewed_at"]
    # case-sensitive on every OS: Windows globbing ignores case and would match the fixed `resume.pdf`
    assert not [f for f in (home / "data").iterdir() if "Resume" in f.name]


@pytest.mark.parametrize(
    "name,data",
    [("a.pdf", b"not a pdf at all"), ("a.pdf", b""), ("a.docx", b"PK-nope"), ("a.docx", b"%PDF"[:4])],
)
def test_rejects_non_resume_bytes(home, conn, name, data):
    with pytest.raises(setup_state.SetupError) as exc:
        setup_state.save_resume(conn, name, data)
    assert exc.value.status == 400
    assert not (home / "data" / "resume.pdf").exists()


def test_pdf_extension_is_not_enough_and_zip_without_document_is_rejected(home, conn):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("notes.txt", "hi")
    with pytest.raises(setup_state.SetupError):
        setup_state.save_resume(conn, "resume.docx", buf.getvalue())


def test_rejects_over_5mb(home, conn):
    with pytest.raises(setup_state.SetupError) as exc:
        setup_state.save_resume(conn, "big.pdf", PDF + b"0" * setup_state.MAX_RESUME_BYTES)
    assert "5 MB" in exc.value.message


def _fake_convert(monkeypatch, calls):
    from jobhunt.resume import docx_resume

    def fake(docx, out_dir):
        calls.append(Path(docx).name)
        out_dir.mkdir(parents=True, exist_ok=True)
        pdf = out_dir / "resume.pdf"
        pdf.write_bytes(PDF + b"from docx")
        return pdf

    monkeypatch.setattr(docx_resume, "docx_to_pdf", fake)


def test_docx_is_converted_and_kept(home, conn, monkeypatch):
    calls: list[str] = []
    _fake_convert(monkeypatch, calls)
    state = setup_state.save_resume(conn, "Jordan CV.docx", make_docx())
    assert calls == ["resume.docx"]
    assert (home / "data" / "resume.local.docx").is_file()
    assert (home / "data" / "resume.pdf").read_bytes().endswith(b"from docx")
    assert state["resume"]["mode"] == "base" and state["resume"]["filename"] == "Jordan CV.docx"


def test_docx_with_ai_tool_still_starts_in_base_mode(home, conn, monkeypatch):
    # Tailoring needs a structured master resume setup does not build, so an upload never
    # switches it on, even when an AI tool is signed in.
    _fake_convert(monkeypatch, [])
    monkeypatch.setattr(setup_state, "_ai_found", lambda: True)
    state = setup_state.save_resume(conn, "cv.docx", make_docx())
    prefs = tomllib.loads((home / setup_state.PREFS_REL).read_text(encoding="utf-8"))
    assert prefs["resume"]["mode"] == "base"
    assert state["resume"]["mode"] == "base" and state["resume"]["ai_found"] is True
    assert setup_state.save_resume(conn, "cv.pdf", PDF)["resume"]["mode"] == "base"
    assert not (home / "data" / "resume.local.docx").exists()


def test_docx_conversion_failure_is_plain_and_keeps_old_resume(home, conn, monkeypatch):
    from jobhunt.resume import docx_resume

    setup_state.save_resume(conn, "old.pdf", PDF)

    def boom(docx, out_dir):
        raise RuntimeError("soffice exploded")

    monkeypatch.setattr(docx_resume, "docx_to_pdf", boom)
    with pytest.raises(setup_state.SetupError) as exc:
        setup_state.save_resume(conn, "new.docx", make_docx())
    assert "soffice" not in exc.value.message
    assert (home / "data" / "resume.pdf").read_bytes() == PDF


# --- search -----------------------------------------------------------------------------------


def test_search_writes_lane_terms_from_the_preset(home, conn):
    from jobhunt import fields

    state = setup_state.save_search(
        conn,
        {"field": "product", "seeking": ["internship", "new_grad"],
         "locations": [{"city": "Chicago", "state": "il"}, {"city": "Austin", "state": "TX"}], "remote_ok": False},
    )
    prefs = tomllib.loads((home / setup_state.PREFS_REL).read_text(encoding="utf-8"))
    preset = fields.get("product")
    assert prefs["field"] == "product" and prefs["seeking"] == ["internship", "new_grad"]
    assert prefs["allow_us_remote"] is False
    assert prefs["lane"]["include_title_terms"] == list(preset.include_title_terms)
    assert "manager" not in prefs["lane"]["exclude_title_terms"]
    assert set(preset.exclude_title_terms) <= set(prefs["lane"]["exclude_title_terms"])
    assert "senior" in prefs["lane"]["exclude_title_terms"]
    assert prefs["city_tiers"] == [{"tier": 1, "cities": ["chicago", "austin"]}]
    assert "new york" not in (home / setup_state.PREFS_REL).read_text(encoding="utf-8").split("[lane]")[0].lower().replace("# ", "")
    assert state["steps"]["search"] and state["search"]["locations"][0] == {"city": "Chicago", "state": "IL"}
    assert state["search"]["field"] == "product" and state["search"]["remote_ok"] is False


def test_search_saves_several_fields_and_keeps_field_as_the_first(home, conn):
    from jobhunt import eligibility, fields

    state = setup_state.save_search(
        conn, {"fields": ["industrial", "consulting", "data"], "seeking": ["internship"],
               "locations": [], "remote_ok": True})
    prefs = tomllib.loads((home / setup_state.PREFS_REL).read_text(encoding="utf-8"))
    assert prefs["field"] == "industrial" and prefs["fields"] == ["industrial", "consulting", "data"]
    for fid in ("industrial", "consulting", "data"):
        assert set(fields.get(fid).include_title_terms) <= set(prefs["lane"]["include_title_terms"])
    assert state["search"]["field"] == "industrial"
    assert state["search"]["fields"] == ["industrial", "consulting", "data"]
    assert state["steps"]["search"]
    assert eligibility.load_preferences(home / setup_state.PREFS_REL).field_ids == ("industrial", "consulting", "data")


def test_search_with_the_old_single_field_still_works_and_old_files_read_back(home, conn):
    state = setup_state.save_search(
        conn, {"field": "finance", "seeking": ["new_grad"], "locations": [], "remote_ok": True})
    assert state["search"]["field"] == "finance" and state["search"]["fields"] == ["finance"]
    path = home / setup_state.PREFS_REL
    text = "\n".join(line for line in path.read_text(encoding="utf-8").splitlines()
                     if not line.startswith("fields ="))
    path.write_text(text + "\n", encoding="utf-8")
    assert setup_state.read_search()["fields"] == ["finance"]


@pytest.mark.parametrize("fields_value", [[], ["nope"], ["a"] * 0 + ["industrial", "consulting", "data", "finance", "software"]])
def test_search_rejects_empty_unknown_or_too_many_fields(home, conn, fields_value):
    with pytest.raises(setup_state.SetupInputError) as caught:
        setup_state.save_search(
            conn, {"fields": fields_value, "seeking": ["internship"], "locations": [], "remote_ok": True})
    assert "field" in caught.value.errors


def test_search_with_no_locations_means_anywhere_in_the_us(home, conn):
    setup_state.save_search(conn, {"field": "software", "seeking": ["new_grad"], "locations": [], "remote_ok": True})
    prefs = tomllib.loads((home / setup_state.PREFS_REL).read_text(encoding="utf-8"))
    assert "city_tiers" not in prefs and prefs["anywhere_in_us"] is True
    assert setup_state.read_search()["locations"] == []
    setup_state.save_search(conn, {"field": "software", "seeking": ["new_grad"],
                                   "locations": [{"city": "Atlanta", "state": "GA"}], "remote_ok": True})
    assert tomllib.loads((home / setup_state.PREFS_REL).read_text(encoding="utf-8"))["anywhere_in_us"] is False


@pytest.mark.parametrize(
    "body,bad",
    [
        ({"field": "astrology", "seeking": ["internship"], "locations": [], "remote_ok": True}, {"field"}),
        ({"field": "software", "seeking": [], "locations": [], "remote_ok": True}, {"seeking"}),
        ({"field": "software", "seeking": ["gig"], "locations": [], "remote_ok": True}, {"seeking"}),
        ({"field": "software", "seeking": ["internship"], "locations": [{"city": ""}], "remote_ok": True}, {"locations"}),
        ({"seeking": ["internship"]}, {"field"}),
    ],
)
def test_search_validation(home, conn, body, bad):
    with pytest.raises(setup_state.SetupInputError) as exc:
        setup_state.save_search(conn, body)
    assert set(exc.value.errors) == bad


# --- find jobs --------------------------------------------------------------------------------


class FakeProc:
    pid = 4242

    def __init__(self, code=None):
        self.code = code

    def poll(self):
        return self.code


def _ready(conn):
    setup_state.save_search(conn, {"field": "software", "seeking": ["new_grad"], "locations": [], "remote_ok": True})


def _add_posting(conn, spid, excluded=None):
    conn.execute(
        "INSERT INTO postings (source, source_posting_id, company, title, status, first_seen_at, last_seen_at)"
        " VALUES ('greenhouse', ?, 'Acme', 'Engineer', 'active', '', '')",
        (spid,),
    )
    pid = conn.execute("SELECT id FROM postings WHERE source_posting_id=?", (spid,)).fetchone()["id"]
    if excluded is not None:
        conn.execute(
            "INSERT INTO scores (posting_id, rubric_version, total, excluded) VALUES (?, 1, 70, ?)", (pid, excluded)
        )
    conn.commit()


def test_find_jobs_requires_a_search(home, conn):
    with pytest.raises(setup_state.SetupError) as exc:
        setup_state.start_find_jobs(conn)
    assert exc.value.status == 400


def test_find_jobs_state_machine(home, conn, monkeypatch):
    _ready(conn)
    spawned = []
    proc = FakeProc()

    def fake_popen(cmd, **kw):
        spawned.append((cmd, kw))
        return proc

    monkeypatch.setattr(setup_state.subprocess, "Popen", fake_popen)
    state = setup_state.start_find_jobs(conn)
    cmd, kw = spawned[0]
    assert cmd[-2:] == ["-m", "jobhunt.setup_state"] and kw["env"]["JOBHUNT_HOME"] == str(home)
    assert state["jobs"]["state"] == "running" and state["jobs"]["started_at"]
    assert state["jobs"]["message"].startswith("Step 1 of 3")
    # One at a time.
    with pytest.raises(setup_state.SetupError) as exc:
        setup_state.start_find_jobs(conn)
    assert exc.value.status == 409
    # Progress written by the child shows up.
    setup_state._write_job(stage="harvest", message="Step 2 of 3: gathering job postings.")
    assert setup_state.get_state(conn)["jobs"]["message"].startswith("Step 2 of 3")
    # Finished: counts come from the database.
    _add_posting(conn, "a", excluded=0)
    _add_posting(conn, "b", excluded=1)
    _add_posting(conn, "c")
    proc.code = 0
    jobs = setup_state.get_state(conn)["jobs"]
    assert jobs["state"] == "done" and (jobs["found"], jobs["matched"]) == (3, 1)
    assert jobs["message"] == "Found 3 postings and 1 look like a fit." and jobs["finished_at"]
    assert setup_state.get_state(conn)["steps"]["jobs"] is True
    # A new run is allowed after it finished.
    proc.code = None
    assert setup_state.start_find_jobs(conn)["jobs"]["state"] == "running"


def test_find_jobs_failure_is_plain_english(home, conn, monkeypatch):
    _ready(conn)
    proc = FakeProc()
    monkeypatch.setattr(setup_state.subprocess, "Popen", lambda cmd, **kw: proc)
    setup_state.start_find_jobs(conn)
    setup_state._write_job(stage="harvest")
    proc.code = 1
    jobs = setup_state.get_state(conn)["jobs"]
    assert jobs["state"] == "failed"
    assert "internet" in jobs["message"] and "Traceback" not in jobs["message"]


def test_find_jobs_child_recorded_failure_wins(home, conn, monkeypatch):
    _ready(conn)
    proc = FakeProc()
    monkeypatch.setattr(setup_state.subprocess, "Popen", lambda cmd, **kw: proc)
    setup_state.start_find_jobs(conn)
    setup_state._write_job(state="failed", message="We could not load the starter company list. Try again in a minute.")
    proc.code = 1
    assert setup_state.get_state(conn)["jobs"]["message"].startswith("We could not load")


def test_find_jobs_stale_running_after_restart(home, conn, monkeypatch):
    _ready(conn)
    setup_state._write_job(state="running", pid=999999999, started_at="x")
    monkeypatch.setattr(setup_state.procutil, "pid_alive", lambda pid: False)
    assert setup_state.get_state(conn)["jobs"]["state"] == "failed"


def test_pipeline_runs_seed_harvest_score_in_order(home, conn, monkeypatch):
    calls = []

    class Done:
        returncode = 0

    monkeypatch.setattr(setup_state.subprocess, "run", lambda cmd, **kw: calls.append(cmd[-1]) or Done())
    assert setup_state._run_pipeline() == 0
    assert calls == ["seed", "harvest", "score"]
    assert setup_state._read_job()["state"] == "done"


def test_pipeline_passes_board_limit_to_harvest_only(home, conn, monkeypatch):
    commands = []

    class Done:
        returncode = 0

    monkeypatch.setenv("JOBHUNT_FIND_JOBS_LIMIT_BOARDS", "3")
    monkeypatch.setattr(setup_state.subprocess, "run", lambda cmd, **kw: commands.append(cmd[4:]) or Done())
    assert setup_state._run_pipeline() == 0
    assert commands == [["seed"], ["harvest", "--limit-boards", "3"], ["score"]]


def test_pipeline_stops_at_first_failed_step(home, monkeypatch):
    calls = []

    class Result:
        def __init__(self, code):
            self.returncode = code

    monkeypatch.setattr(
        setup_state.subprocess, "run", lambda cmd, **kw: calls.append(cmd[-1]) or Result(1 if cmd[-1] == "harvest" else 0)
    )
    assert setup_state._run_pipeline() == 1
    assert calls == ["seed", "harvest"]
    job = setup_state._read_job()
    assert job["state"] == "failed" and "internet" in job["message"]
    assert paths.home() == home


def test_citizenship_round_trip_and_gating(home, conn):
    setup_state.save_profile(conn, dict(STUDENT, citizenship="permanent_resident"))
    assert setup_state.read_profile()["citizenship"] == "permanent_resident"
    assert profile_store.get_answers(conn)["citizenship"] == "permanent_resident"
    # Empty clears it, an unknown value is refused, a non-citizen profile drops it.
    setup_state.save_profile(conn, dict(STUDENT, citizenship=""))
    assert setup_state.read_profile()["citizenship"] == ""
    assert "citizenship" not in profile_store.get_answers(conn)
    with pytest.raises(setup_state.SetupInputError):
        setup_state.validate_profile(dict(STUDENT, citizenship="dual"))
    dropped = setup_state.validate_profile(
        dict(STUDENT, citizenship="us_citizen", work_authorization="needs_sponsorship"))
    assert dropped["citizenship"] == ""


def test_self_identification_round_trip_defaults_and_scrub(home, conn):
    keys = ("gender", "race_ethnicity", "hispanic_latino", "veteran_status", "disability_status")
    setup_state.save_profile(conn, dict(STUDENT))  # nothing sent: every key is Decline, none stored
    assert {k: setup_state.read_profile()[k] for k in keys} == dict.fromkeys(keys, "Decline")
    assert not set(keys) & set(profile_store.get_answers(conn))
    chosen = {"gender": "Male", "race_ethnicity": "Asian", "hispanic_latino": "No",
              "veteran_status": "Not a protected veteran", "disability_status": "Decline"}
    setup_state.save_profile(conn, dict(STUDENT, **chosen))
    assert setup_state.read_profile()["race_ethnicity"] == "Asian"
    stored = profile_store.get_answers(conn)
    assert {k: stored.get(k) for k in keys} == {**chosen, "disability_status": None}
    # a later persona scrub leaves them alone, and going back to Decline clears them
    setup_state._write_sidecar(persona_scrubbed=False)
    setup_state.scrub_example_persona(conn)
    assert profile_store.get_answers(conn)["gender"] == "Male"
    setup_state.save_profile(conn, dict(STUDENT, gender="Decline"))
    assert "gender" not in profile_store.get_answers(conn)
    assert setup_state.read_profile()["gender"] == "Decline"
    with pytest.raises(setup_state.SetupInputError):
        setup_state.validate_profile(dict(STUDENT, gender="Robot"))
    with pytest.raises(setup_state.SetupInputError):
        setup_state.validate_profile(dict(STUDENT, race_ethnicity="Hispanic or Latino", hispanic_latino="No"))
