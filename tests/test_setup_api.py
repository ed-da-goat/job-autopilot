"""The /api/setup routes and the same-origin guard on every state-changing route."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from jobhunt import setup_state
from jobhunt.web import guard
from jobhunt.web.app import app, get_db_path

from tests.test_setup_state import PDF, STUDENT, FakeProc, make_docx


@pytest.fixture
def http(tmp_path, monkeypatch):
    root = tmp_path / "home"
    root.mkdir()
    monkeypatch.setenv("JOBHUNT_HOME", str(root))
    monkeypatch.setattr(setup_state, "_ai_found", lambda: False)
    monkeypatch.setattr(setup_state, "_PROC", None)
    db_path = root / "data" / "jobhunt.db"
    app.dependency_overrides[get_db_path] = lambda: db_path
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


SEARCH = {"field": "industrial", "seeking": ["internship"], "locations": [], "remote_ok": True}


def test_get_setup_shape(http):
    body = http.get("/api/setup").json()
    assert set(body) == {"steps", "complete", "profile", "resume", "search", "fields", "jobs", "cover_letter"}
    assert body["steps"] == {"profile": False, "resume": False, "search": False, "jobs": False}
    assert set(body["profile"]) == set(STUDENT) | {
        "citizenship", "gender", "race_ethnicity", "hispanic_latino", "veteran_status", "disability_status",
    }
    assert set(body["resume"]) == {"present", "filename", "uploaded_at", "mode", "ai_found"}
    assert set(body["jobs"]) == {"state", "message", "found", "matched", "started_at", "finished_at"}


def test_full_setup_flow_reaches_complete(http):
    assert http.post("/api/setup/profile", json=STUDENT).json()["steps"]["profile"] is True
    r = http.post("/api/setup/resume", files={"file": ("cv.pdf", PDF, "application/pdf")})
    assert r.status_code == 200 and r.json()["steps"]["resume"] is True
    r = http.post("/api/setup/search", json=SEARCH)
    assert r.status_code == 200 and r.json()["complete"] is True
    assert http.get("/api/setup").json()["complete"] is True


def test_profile_validation_is_422_with_errors(http):
    r = http.post("/api/setup/profile", json={**STUDENT, "phone": "12", "work_authorization": "maybe"})
    assert r.status_code == 422
    assert set(r.json()["errors"]) == {"phone", "work_authorization"}
    assert http.post("/api/setup/profile", json=["x"]).status_code == 422
    assert http.post("/api/setup/profile").status_code == 422


def test_resume_errors_are_400_with_error(http):
    r = http.post("/api/setup/resume", files={"file": ("cv.pdf", b"hello", "application/pdf")})
    assert r.status_code == 400 and "PDF" in r.json()["error"]
    assert http.post("/api/setup/resume").status_code == 400
    big = PDF + b"0" * setup_state.MAX_RESUME_BYTES
    r = http.post("/api/setup/resume", files={"file": ("cv.pdf", big, "application/pdf")})
    assert r.status_code == 400 and "5 MB" in r.json()["error"]


def test_resume_docx_route(http, monkeypatch):
    from jobhunt.resume import docx_resume

    def fake(docx, out_dir):
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "r.pdf").write_bytes(PDF)
        return out_dir / "r.pdf"

    monkeypatch.setattr(docx_resume, "docx_to_pdf", fake)
    r = http.post("/api/setup/resume", files={"file": ("cv.docx", make_docx(), "application/octet-stream")})
    assert r.status_code == 200 and r.json()["resume"]["filename"] == "cv.docx"


def test_search_validation_is_422(http):
    r = http.post("/api/setup/search", json={**SEARCH, "field": "nope", "seeking": []})
    assert r.status_code == 422 and set(r.json()["errors"]) == {"field", "seeking"}


def test_find_jobs_route_states(http, monkeypatch):
    assert http.post("/api/setup/find-jobs").status_code == 400  # no search yet
    http.post("/api/setup/search", json=SEARCH)
    proc = FakeProc()
    monkeypatch.setattr(setup_state.subprocess, "Popen", lambda cmd, **kw: proc)
    r = http.post("/api/setup/find-jobs")
    assert r.status_code == 200 and r.json()["jobs"]["state"] == "running"
    r = http.post("/api/setup/find-jobs")
    assert r.status_code == 409 and "already running" in r.json()["error"]
    proc.code = 0
    assert http.get("/api/setup").json()["jobs"]["state"] == "done"


# --- same-origin guard ------------------------------------------------------------------------


def test_cross_origin_post_is_blocked_everywhere(http):
    for origin in ("https://evil.example", "http://evil.example:8787", "null", "http://127.0.0.1.evil.example"):
        r = http.post("/api/setup/search", json=SEARCH, headers={"Origin": origin})
        assert r.status_code == 403, origin
        assert "error" in r.json()
    # An existing, non-setup state-changing route is covered as well.
    assert http.post("/api/apply-session", json={}, headers={"Origin": "https://evil.example"}).status_code == 403
    assert http.post("/qualify/1", data={"tier": "top20"}, headers={"Origin": "https://evil.example"}).status_code == 403
    assert http.get("/api/setup").json()["steps"]["search"] is False  # nothing was written


def test_same_origin_and_no_origin_pass(http):
    for origin in ("http://127.0.0.1:8787", "http://localhost:8787", "http://[::1]:8787"):
        assert http.post("/api/setup/search", json=SEARCH, headers={"Origin": origin}).status_code == 200
    assert http.post("/api/setup/search", json=SEARCH).status_code == 200  # curl: no Origin


def test_get_is_unaffected_by_origin(http):
    assert http.get("/api/setup", headers={"Origin": "https://evil.example"}).status_code == 200


def test_dns_rebinding_host_is_blocked(http):
    rebound = TestClient(app, base_url="http://evil.example:8787")
    assert rebound.post("/api/setup/search", json=SEARCH).status_code == 403
    assert rebound.get("/api/setup").status_code == 200  # reads stay open; the page cannot read cross-origin anyway
    local = TestClient(app, base_url="http://127.0.0.1:8787")
    assert local.post("/api/setup/search", json=SEARCH).status_code == 200
    assert TestClient(app, base_url="http://localhost:8787").post("/api/setup/search", json=SEARCH).status_code == 200


def test_testserver_host_only_allowed_in_test_mode(http, monkeypatch):
    monkeypatch.setattr(guard, "TEST_HOSTS", set())
    assert http.post("/api/setup/search", json=SEARCH).status_code == 403
    assert TestClient(app, base_url="http://127.0.0.1:8787").post("/api/setup/search", json=SEARCH).status_code == 200


def test_terms_and_preferred_name_round_trip_over_the_api(http):
    r = http.post("/api/setup/search", json={**SEARCH, "terms": ["summer"]})
    assert r.status_code == 200 and r.json()["search"]["terms"] == ["summer"]
    assert http.get("/api/setup").json()["search"]["terms"] == ["summer"]
    r = http.post("/api/setup/search", json={**SEARCH, "terms": ["monsoon"]})
    assert r.status_code == 422 and set(r.json()["errors"]) == {"terms"}
    r = http.post("/api/setup/profile", json={**STUDENT, "preferred_name": "Jo"})
    assert r.status_code == 200 and r.json()["profile"]["preferred_name"] == "Jo"


def test_search_accepts_a_fields_list_and_the_legacy_field(http):
    body = {k: v for k, v in SEARCH.items() if k != "field"}
    r = http.post("/api/setup/search", json={**body, "fields": ["industrial", "consulting"]})
    assert r.status_code == 200
    assert r.json()["search"]["fields"] == ["industrial", "consulting"]
    assert r.json()["search"]["field"] == "industrial"
    r = http.post("/api/setup/search", json={**body, "field": "finance"})
    assert r.status_code == 200 and r.json()["search"]["fields"] == ["finance"]
    r = http.post("/api/setup/search", json={**body, "fields": ["industrial", "consulting", "data", "finance", "software"]})
    assert r.status_code == 422 and "field" in r.json()["errors"]


def test_cover_letter_shape_and_round_trip(http):
    body = http.get("/api/setup").json()
    assert body["cover_letter"] == {
        "template": "", "attach": False, "placeholders": ["company", "role"], "max_chars": 6000,
    }
    assert body["steps"] == {"profile": False, "resume": False, "search": False, "jobs": False}  # optional: no step
    letter = "Dear {{company}} team,\n\nI would like the {{role}} role."
    r = http.post("/api/setup/cover-letter", json={"template": letter, "attach": True})
    assert r.status_code == 200
    saved = r.json()["cover_letter"]
    assert saved["template"] == letter and saved["attach"] is True
    assert http.get("/api/setup").json()["cover_letter"] == saved
    # the box can be turned off again without losing the text
    r = http.post("/api/setup/cover-letter", json={"template": letter, "attach": False})
    assert r.json()["cover_letter"]["attach"] is False and r.json()["cover_letter"]["template"] == letter


def test_cover_letter_validation_is_422_and_saves_nothing(http):
    r = http.post("/api/setup/cover-letter", json={"template": "Hi {{name}}", "attach": False})
    assert r.status_code == 422 and set(r.json()["errors"]) == {"template"}
    r = http.post("/api/setup/cover-letter", json={"template": "   ", "attach": True})
    assert r.status_code == 422 and set(r.json()["errors"]) == {"attach"}
    r = http.post("/api/setup/cover-letter", json={"template": 5, "attach": "yes"})
    assert r.status_code == 422 and set(r.json()["errors"]) == {"template", "attach"}
    r = http.post("/api/setup/cover-letter", json={"template": "\n".join(["line"] * 90), "attach": False})
    assert r.status_code == 422 and "one page" in r.json()["errors"]["template"]
    assert http.post("/api/setup/cover-letter", json=["x"]).status_code == 422
    assert http.get("/api/setup").json()["cover_letter"]["template"] == ""


def test_cover_letter_preview_fills_a_sample_posting_and_saves_nothing(http):
    http.post("/api/setup/profile", json=STUDENT)
    r = http.post("/api/setup/cover-letter/preview", json={"template": "Hello {{company}}, re {{role}}."})
    body = r.json()
    assert r.status_code == 200 and body["ok"] is True and body["error"] == ""
    assert body["text"].splitlines()[0] == STUDENT["full_name"]
    assert "Hello Example Co, re Analyst." in body["text"]
    bad = http.post("/api/setup/cover-letter/preview", json={"template": "{{x}}"}).json()
    assert bad["ok"] is False and "double braces" in bad["error"]
    assert http.get("/api/setup").json()["cover_letter"]["template"] == ""
