# ruff: noqa: F811
"""The answer bank: saved reusable essays. It only pre-fills; the student saves per posting."""

from __future__ import annotations

import json
import sqlite3

import pytest

from jobhunt import answer_bank, autopilot_state, db
from jobhunt.apply_assist import job_answers
from jobhunt.apply_assist import questions as qa
from jobhunt.apply_assist.schema import FieldSpec, Resolution
from tests.test_autopilot_api import http  # noqa: F401  # the fixture
from tests.test_autopilot_questions import _park

WHY = "Why are you interested in working for Ursa Major?"
BEST = "What is the most impressive thing you have ever accomplished?"
CONSENT = "I consent to processing of my personal information"
ESSAYS = {qa.norm_label(WHY): 0, qa.norm_label(BEST): 400}


def _blocker(label, reason="unrecognized field"):
    return f"required field needs a human: {label} ({reason})"


def _park_essays(home, pid, company, blockers):
    root = _park(home, pid, company, blockers)
    rows = [json.loads(x) for x in (root / "needs-you.jsonl").read_text().splitlines()]
    rows[-1]["essays"] = ESSAYS
    (root / "needs-you.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


def _conn(home):
    return db.connect(home / "data" / "jobhunt.db")


def _add_posting(conn, pid, company):
    conn.execute(
        "INSERT INTO postings (id, source, source_posting_id, company, title, first_seen_at, last_seen_at) "
        "VALUES (?, 'greenhouse', ?, ?, 'Analyst', 'x', 'x')", (pid, str(pid), company))
    conn.commit()


def test_the_schema_is_v11_and_a_v10_database_gains_the_bank(tmp_path):
    assert db.SCHEMA_VERSION == 11
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA user_version=10")
    conn.commit()
    conn.close()
    upgraded = db.connect(path)
    assert upgraded.execute("PRAGMA user_version").fetchone()[0] == 11
    assert upgraded.execute("SELECT COUNT(*) FROM answer_bank").fetchone()[0] == 0


def test_bank_crud(tmp_path):
    conn = db.connect(tmp_path / "b.db")
    first = answer_bank.add(conn, "  Why here ", "Line one.\r\n\r\nLine two.  ")
    assert answer_bank.list_answers(conn) == [{"id": first, "title": "Why here", "text": "Line one.\n\nLine two."}]
    with pytest.raises(ValueError):
        answer_bank.add(conn, "Why here", "again")  # a title is used once
    with pytest.raises(ValueError):
        answer_bank.add(conn, "", "text")
    answer_bank.update(conn, first, "Why here (short)", "New text")
    assert answer_bank.list_answers(conn)[0]["title"] == "Why here (short)"
    with pytest.raises(ValueError):
        answer_bank.update(conn, 999, "x", "y")
    answer_bank.delete(conn, first)
    assert answer_bank.list_answers(conn) == []


def test_bank_http_round_trip(http):
    added = http.post("/api/autopilot/bank", json={"title": "Why", "text": "Because."})
    assert added.status_code == 200 and added.json()["answer_bank"][0]["title"] == "Why"
    assert http.get("/api/autopilot/bank").json() == added.json()
    assert "answer_bank" not in http.get("/api/autopilot").json()
    bank_id = added.json()["answer_bank"][0]["id"]
    assert http.post("/api/autopilot/bank", json={"title": "", "text": "x"}).status_code == 400
    changed = http.put(f"/api/autopilot/bank/{bank_id}", json={"title": "Why 2", "text": "Because 2."})
    assert changed.json()["answer_bank"][0]["text"] == "Because 2."
    gone = http.delete(f"/api/autopilot/bank/{bank_id}")
    assert gone.json()["answer_bank"] == []


def test_choosing_a_bank_answer_writes_only_a_per_job_row(http):
    home = autopilot_state._home()
    _park_essays(home, 7, "Ursa Major", [_blocker(WHY)])
    _park_essays(home, 8, "Globex", [_blocker(WHY)])
    http.post("/api/autopilot/bank", json={"title": "Why here", "text": "I like hard problems."})
    state = http.get("/api/autopilot").json()
    bank = http.get("/api/autopilot/bank").json()["answer_bank"]
    mine = [q for q in state["job_questions"] if q["posting_id"] == 7]
    assert mine and mine[0]["kind"] == "essay"
    conn = _conn(home)
    before = conn.execute("SELECT COUNT(*) FROM application_answers").fetchone()[0]
    # the page pre-fills from the bank, then posts the text it shows: the same call as a typed answer
    picked = bank[0]["text"]
    ok = http.post("/api/autopilot/answer-for-job", json={"posting_id": 7, "id": mine[0]["id"], "value": picked})
    assert ok.status_code == 200
    assert job_answers.get_for_posting(conn, 7) == {qa.job_key(7, WHY): "I like hard problems."}
    assert job_answers.get_for_posting(conn, 8) == {}  # the other posting is untouched
    assert conn.execute("SELECT COUNT(*) FROM application_answers").fetchone()[0] == before
    assert [r["text"] for r in conn.execute("SELECT text FROM answer_bank")] == ["I like hard problems."]
    assert {q["posting_id"] for q in ok.json()["job_questions"]} == {8}


def test_another_companys_name_is_warned_about_before_it_is_saved_for_this_job(http):
    home = autopilot_state._home()
    _park_essays(home, 7, "Ursa Major", [_blocker(WHY)])
    conn = _conn(home)
    _add_posting(conn, 1, "Ursa Major")
    _add_posting(conn, 2, "Globex Corporation")
    text = "I want to build rockets, and Globex Corporation did not offer that."
    qid = qa.custom_key(WHY)
    body = {"posting_id": 7, "id": qid, "value": text}
    warned = http.post("/api/autopilot/answer-for-job", json=body)
    assert warned.status_code == 409 and "Globex Corporation" in warned.json()["error"]
    assert job_answers.get_for_posting(conn, 7) == {}  # nothing was stored
    ok = http.post("/api/autopilot/answer-for-job", json={**body, "confirm_companies": True})
    assert ok.status_code == 200
    assert job_answers.get_for_posting(conn, 7) == {qa.job_key(7, WHY): text}
    # the posting's own name never warns, and neither does text with no other company in it
    assert answer_bank.other_companies("Ursa Major builds engines.", "Ursa Major", ["Ursa Major", "Globex Corporation"]) == []
    assert answer_bank.other_companies("Acme Labs rocks.", "Acme", ["Acme Labs"]) == []
    state = http.post("/api/autopilot/bank", json={"title": "Mentions", "text": text}).json()
    assert state["answer_bank"][0]["companies"] == ["Globex Corporation"]


def test_an_over_length_essay_is_refused_at_save_and_offered_again(http):
    home = autopilot_state._home()
    _park_essays(home, 7, "Ursa Major", [_blocker(BEST, "held back: your saved answer is 900 characters and the box takes 400")])
    state = http.get("/api/autopilot").json()
    row = [q for q in state["job_questions"] if q["posting_id"] == 7][0]
    assert row["kind"] == "essay" and row["max"] == 400
    r = http.post("/api/autopilot/answer-for-job", json={"posting_id": 7, "id": row["id"], "value": "x" * 401})
    assert r.status_code == 400 and "400" in r.json()["error"]
    assert job_answers.get_for_posting(_conn(home), 7) == {}
    # an answer saved earlier that the box now refuses is offered again
    conn = _conn(home)
    job_answers.set_answer(conn, 7, BEST, "y" * 500)
    again = http.get("/api/autopilot").json()["job_questions"]
    assert [q["id"] for q in again if q["posting_id"] == 7] == [row["id"]]


def test_a_consent_question_is_never_offered_even_as_an_essay_box(http):
    home = autopilot_state._home()
    rows = {qa.norm_label(CONSENT): 0, qa.norm_label(WHY): 0}
    root = _park(home, 7, "Ursa Major", [_blocker(CONSENT), _blocker(WHY)])
    entry = json.loads((root / "needs-you.jsonl").read_text().splitlines()[-1])
    entry["essays"] = rows
    (root / "needs-you.jsonl").write_text(json.dumps(entry) + "\n", encoding="utf-8")
    got = http.get("/api/autopilot").json()["job_questions"]
    assert [q["label"] for q in got] == [WHY]  # control: the essay is offered, the consent is not


def test_the_run_records_the_long_text_boxes_it_left_unanswered():
    from types import SimpleNamespace

    boxes = [
        Resolution(FieldSpec(selector="#a", kind="textarea", label=WHY, maxlength=250), None, "ask"),
        Resolution(FieldSpec(selector="#b", kind="text", label="Notes"), None, "ask"),
    ]
    assert job_answers.essays_of(SimpleNamespace(residual=boxes)) == {qa.norm_label(WHY): 250}


def test_the_fill_path_does_not_import_the_bank():
    import pathlib

    root = pathlib.Path(__file__).resolve().parents[1] / "jobhunt"
    for name in ("apply_assist/solve.py", "apply_assist/provenance.py", "apply_assist/fill.py", "autoapply.py"):
        assert "answer_bank" not in (root / name).read_text(encoding="utf-8"), name
