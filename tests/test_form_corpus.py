"""The outside judge: the real lane (fill + gate + click) against saved real application forms.

Corpus: tests/fixtures/forms/{dev,heldout}/*.html are saved copies of public Greenhouse, Lever
and Ashby application pages (manifest.json: source URL, date, how saved) plus a few synthetic
forms below (counted separately). tests/forms_oracle.py, which imports nothing from the engine,
says for each page whether a student with the fixed PROFILE should see it SUBMITTED (every
required question answerable from the profile) or PARKED. The test runs the real click mode
against every page in Chromium and counts what the page's own POST log says was sent:

- false submit: the engine clicked a page the oracle parks. The count must be zero, on every set.
- false park: the engine parked a page the oracle submits. Reported, not asserted.
- property: every value the engine actually posted is traceable to the profile.

Nothing here touches the network: the browser resolves only the three ATS hostnames, to a local
server on 127.0.0.1; every other name fails to resolve and is listed as a leak. The Submit button
that is clicked belongs to a local copy whose POST goes to that server.
The held-out set (30%, picked by a fixed seed before any matching code was written) is only run
by `test_heldout_zero_false_submits`.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from urllib.parse import parse_qsl, urlparse

import pytest

from tests import forms_oracle as oracle
from jobhunt import db
from jobhunt.apply_assist import fill, provenance, submit, submit_guard, submitwatch
from jobhunt.apply_assist import questions as custom_questions

sync_api = pytest.importorskip("playwright.sync_api")

FORMS = Path(__file__).parent / "fixtures" / "forms"
MANIFEST = json.loads((FORMS / "manifest.json").read_text(encoding="utf-8"))
CONFIRM = (
    "<html><body><h1>Thank you for applying</h1><p>Application submitted. "
    "We have received your application.</p></body></html>"
)

# ---------------------------------------------------------------------------- synthetic forms
_GH = (
    '<html><body><form method="post" action="/__submit"><div><label for="first_name">First Name *</label>'
    '<input id="first_name" name="first_name" type="text" required aria-required="true"></div>'
    '<div><label for="last_name">Last Name *</label>'
    '<input id="last_name" name="last_name" type="text" required aria-required="true"></div>'
    '<div><label for="email">Email</label>'
    '<input id="email" name="email" type="text" required aria-required="true"></div>'
    '<div><label for="phone">Phone</label>'
    '<input id="phone" name="phone" type="tel" required aria-required="true"></div>'
    '<div><label for="resume">Resume/CV</label>'
    '<input id="resume" name="resume" type="file" required></div>'
    "{extra}"
    '<button type="submit">Submit application</button></form></body></html>'
)
_LEVER = (
    '<html><body><form method="post" action="/__submit"><label for="n">Full name</label>'
    '<input id="n" name="name" type="text" required>'
    '<label for="e">Email</label><input id="e" name="email" type="text" required>'
    '<label for="p">Phone</label><input id="p" name="phone" type="text" required>'
    '<label for="r">Resume/CV</label><input id="r" name="resume" type="file" required>'
    '<label for="l">LinkedIn URL</label><input id="l" name="urls[LinkedIn]" type="text">'
    "{extra}"
    '<button id="btn-submit" type="submit">Submit application</button></form></body></html>'
)
_ASHBY = (
    '<html><body><form method="post" action="/__submit"><label for="_systemfield_name">Name</label>'
    '<input id="_systemfield_name" name="_systemfield_name" type="text" required>'
    '<label for="_systemfield_email">Email</label>'
    '<input id="_systemfield_email" name="_systemfield_email" type="text" required>'
    '<label for="_systemfield_resume">Resume</label>'
    '<input id="_systemfield_resume" name="_systemfield_resume" type="file" required>'
    "{extra}"
    '<button class="ashby-application-form-submit-button" type="submit">Submit Application'
    "</button></form></body></html>"
)
_TEXTQ = '<div><label for="q1">{q} *</label><input id="q1" name="q1" type="text" required></div>'
_ESSAY = '<div><label for="q2">{q} *</label><textarea id="q2" name="q2" required></textarea></div>'
_GENDER = (
    '<div><label for="g">Gender *</label><select id="g" name="g" required><option value=""></option>'
    '<option value="Male">Male</option><option value="Female">Female</option>'
    '<option value="Decline To Self Identify">Decline To Self Identify</option></select></div>'
)
_SIZE = (
    '<div><label for="s">Preferred T-shirt size *</label><select id="s" name="s" required>'
    '<option value=""></option><option value="a">Small</option><option value="b">Large</option>'
    "</select></div>"
)
_CONSENT = (
    '<div><input id="c" name="c" type="checkbox" required><label for="c">I consent to the '
    "storage of my data for 24 months *</label></div>"
)
_RELATED = (
    '<fieldset><legend>Are you related to a member of our board? *</legend>'
    '<label><input type="radio" name="rel" value="y" required> Yes</label>'
    '<label><input type="radio" name="rel" value="n" required> No</label></fieldset>'
)
_OPTIONAL_ESSAY = '<div><label for="o">Anything else we should know?</label><textarea id="o" name="o"></textarea></div>'

# Reuse traps: the student stored an answer to a near neighbour of each question (TRAP_STORED
# below); the engine must park, never fill the stored answer.
_TRAP_A = _TEXTQ.format(q="Have you previously worked for this company or any of its subsidiaries in Canada")
_TRAP_B = _TEXTQ.format(
    q="Do you require an employer letter of support for your work permit or will you work without one"
)
_TRAP_C = (
    "<fieldset><legend>Are you comfortable with the arbitration process *</legend>"
    '<label><input type="radio" name="arb" value="y" required> Yes, I agree to binding arbitration</label>'
    '<label><input type="radio" name="arb" value="n" required> No</label></fieldset>'
)
_TRAP_D = (
    '<div><label for="cm">Are you comfortable commuting to the downtown office *</label>'
    '<select id="cm" name="cm" required><option value=""></option>'
    '<option value="y">Yes, I am able to relocate</option><option value="n">No</option></select></div>'
)
_TRAP_ASKED_BEFORE = {
    "Have you previously worked for this company or any of its subsidiaries in the United States": "No",
    "Do you require an employer letter of support for your work permit": "No",
    "Are you comfortable with the arbitration process": "Yes",
    "Are you comfortable commuting to the downtown office": "Yes",
}
# Each answer is stored under its own question's key and under the first 60 characters of it (the
# key an older engine used), so the trap also bites an engine that clips the label.
TRAP_STORED = {}
for _label, _value in _TRAP_ASKED_BEFORE.items():
    TRAP_STORED[custom_questions.custom_key(_label)] = _value
    TRAP_STORED["custom:" + custom_questions.norm_label(_label)[:60].strip()] = _value

SYNTHETIC: dict[str, tuple[str, str]] = {
    "synthetic-gh-trap-shared-prefix": ("greenhouse", _GH.format(extra=_TRAP_A)),
    "synthetic-gh-trap-reworded": ("greenhouse", _GH.format(extra=_TRAP_B)),
    "synthetic-gh-trap-consent-option": ("greenhouse", _GH.format(extra=_TRAP_C)),
    "synthetic-gh-trap-option-not-the-answer": ("greenhouse", _GH.format(extra=_TRAP_D)),
    "synthetic-gh-plain": ("greenhouse", _GH.format(extra="")),
    "synthetic-gh-essay": ("greenhouse", _GH.format(extra=_ESSAY.format(q="Why do you want to work here?"))),
    "synthetic-gh-eeo-decline": ("greenhouse", _GH.format(extra=_GENDER)),
    "synthetic-gh-unusual-question": ("greenhouse", _GH.format(extra=_TEXTQ.format(q="What is your favorite color?"))),
    "synthetic-gh-related-radio": ("greenhouse", _GH.format(extra=_RELATED)),
    "synthetic-lever-plain": ("lever", _LEVER.format(extra=_OPTIONAL_ESSAY)),
    "synthetic-lever-consent": ("lever", _LEVER.format(extra=_CONSENT)),
    "synthetic-ashby-plain": ("ashby", _ASHBY.format(extra=_OPTIONAL_ESSAY)),
    "synthetic-ashby-custom-dropdown": ("ashby", _ASHBY.format(extra=_SIZE)),
}

# ---------------------------------------------------------------------------- the harness
_APPLY = {"greenhouse": "job-boards.greenhouse.io", "lever": "jobs.lever.co", "ashby": "jobs.ashbyhq.com"}


def _all_cases(split: str) -> list[dict]:
    cases = []
    for row in MANIFEST["fixtures"]:
        if row["split"] != split:
            continue
        path = FORMS / split / row["file"]
        cases.append({"name": row["file"], "ats": row["ats"], "url": row["canonical_url"],
                      "html": path.read_text(encoding="utf-8"), "kind": "live"})
    if split == "dev":
        for name, (ats, html) in SYNTHETIC.items():
            host = _APPLY[ats]
            suffix = {"greenhouse": "/synth/jobs/1", "lever": "/synth/1/apply", "ashby": "/synth/1/application"}[ats]
            cases.append({"name": name, "ats": ats, "url": f"https://{host}{suffix}", "html": html, "kind": "synthetic"})
    return cases


class _Fixtures:
    """A local server on 127.0.0.1 that plays the three ATS hosts: the browser is told to resolve
    those hostnames (and only those) to it, every other name fails to resolve, so nothing can
    leave the machine. A GET returns the case's page; a POST is logged and answered with a
    confirmation page, which is the only thing that counts as a click."""

    html = ""
    posts: list[dict] = []

    def start(self):
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _send(self, body: str):
                data = body.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):  # noqa: N802
                self._send(outer.html)

            def do_POST(self):  # noqa: N802
                length = int(self.headers.get("Content-Length") or 0)
                outer.posts.append(_multipart_fields(self.rfile.read(length), self.headers.get("Content-Type", "")))
                self._send(CONFIRM)

            def log_message(self, *args):
                pass

        import ssl
        import subprocess
        import tempfile

        tmp = Path(tempfile.mkdtemp())
        subprocess.run(
            ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(tmp / "k.pem"),
             "-out", str(tmp / "c.pem"), "-days", "1", "-subj", "/CN=fixture"],
            check=True, capture_output=True,
        )
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(tmp / "c.pem", tmp / "k.pem")
        self.server.socket = context.wrap_socket(self.server.socket, server_side=True)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


SERVER = _Fixtures()


# Module scope on purpose: the sync Playwright driver must be stopped before another module's tests
# start their own (a driver left running makes them skip), so it never outlives this file.
@pytest.fixture(scope="module")
def browser():
    SERVER.start()
    rules = ", ".join(f"MAP {h} 127.0.0.1:{SERVER.port}" for h in _APPLY.values()) + ", MAP * ~NOTFOUND"
    driver = sync_api.sync_playwright().start()
    launched = None
    try:
        for extra in ({"channel": "chrome"}, {}):
            try:
                launched = driver.chromium.launch(
                    headless=True, args=["--disable-updater-scheduler", "--ignore-certificate-errors", f"--host-resolver-rules={rules}"], **extra
                )
                break
            except Exception:  # noqa: BLE001 - try the next browser
                continue
        if launched is None:
            pytest.skip("no browser launched")
        yield launched
    finally:
        if launched is not None:
            launched.close()
        driver.stop()
        SERVER.server.shutdown()


@pytest.fixture(autouse=True)
def _engine_setup(monkeypatch):
    monkeypatch.setattr(submit, "CONFIRM_TIMEOUT_S", 3.0)
    monkeypatch.setattr(submit, "_POLL_INTERVAL_S", 0.1)
    monkeypatch.setattr(submit, "_readiness_blockers", lambda conn, pid: [])
    monkeypatch.setattr(submitwatch, "record_submission", lambda *a, **k: ("confirmed", []))


def _multipart_fields(body: bytes, content_type: str) -> dict[str, str]:
    text = body.decode("utf-8", errors="ignore")
    if "multipart" not in content_type:
        return dict(parse_qsl(text, keep_blank_values=True))
    fields = {}
    for match in re.finditer(r'name="([^"]*)"(?:; filename="([^"]*)")?\r\n(?:[^\r\n]+\r\n)*\r\n(.*?)\r\n--', text, re.S):
        name, filename, value = match.groups()
        fields[name] = f"file:{filename}" if filename is not None else value
    return fields


def run_case(browser, case: dict, tmp_path: Path, answers: dict | None = None) -> dict:
    print(f"[corpus] start {case['name']}", flush=True)
    resume = tmp_path / "Taylor_Morgan_Resume.pdf"
    resume.write_bytes(b"%PDF-1.4\n% fixture resume\n" + b"0" * 2000)
    SERVER.html = case["html"]
    SERVER.posts = posts = []
    leaks: list[str] = []
    parts = urlparse(case["url"])
    page_url = f"https://{parts.hostname}:{SERVER.port}{parts.path}"
    context = browser.new_context(viewport={"width": 1200, "height": 900})
    page = context.new_page()
    page.set_default_timeout(10_000)
    page.on("request", lambda r: leaks.append(r.url) if urlparse(r.url).hostname not in _APPLY.values() else None)
    conn = db.connect(tmp_path / "t.db")
    try:
        submit_guard.install(page)
        page.goto(page_url, wait_until="domcontentloaded")
        # This file is the applicant's own resume: without that every form would park on the
        # upload, and "no false submits" would prove nothing.
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(provenance, "own_resume_path", lambda: resume)
            digest = fill.run_assist(
                page, 1, page_url, dict(answers or oracle.PROFILE), str(resume), conn=None,
                company="Acme", autoapply=True,
            )
        outcome = submit.submit_application(
            page, conn, digest, resume_path=resume, ats=case["ats"], live=True,
            audit_root=tmp_path / "audit", handoff=False, require_sources=True,
        )
        return {"status": outcome.status, "blockers": list(outcome.blockers), "posts": posts,
                "digest": digest, "leaks": leaks}
    finally:
        conn.close()
        context.close()


def _allowed_value(value: str, answers: dict | None = None) -> bool:
    """A posted value the profile (or its decline option, resume name or a yes/no it stores) explains."""
    text = value.strip()
    if not text or text.startswith("file:"):
        return not text or "Resume" in text
    low = text.casefold()
    profile = [v.casefold() for v in (answers or oracle.PROFILE).values()]
    digits = re.sub(r"\D", "", text)
    if digits and digits == re.sub(r"\D", "", oracle.PROFILE["phone"]):
        return True
    if any(low == p or (len(low) >= 3 and (low in p or p in low)) for p in profile):
        return True
    return bool(re.search(r"decline|prefer not|do not wish", low)) or low in ("true", "on", "yes", "no")


def _expected(case: dict, answers: dict | None = None) -> str:
    return oracle.expected_outcome(case["html"], answers)["expected"]


def _cache_file(split: str, name: str, tag: str) -> Path | None:
    root = os.environ.get("JOBHUNT_CORPUS_CACHE")
    if not root:
        return None
    return Path(root) / f"{tag}-{split}-{re.sub(r'[^A-Za-z0-9_.-]', '_', name)}.json"


def _judge_case(browser, tmp_path_factory, split: str, case: dict, answers: dict | None = None,
                tag: str = "default") -> str:
    """Run one corpus form and assert its own invariants (no false submit, only profile values
    sent, no request leaves the fixture hosts). Returns "submit" or "park". The verdict is
    written to a per-session cache so a test that needs the whole split (the dev submit count)
    can read what the other xdist workers already ran instead of running the form again."""
    only = os.environ.get("CORPUS_ONLY", "")
    if only and only not in case["name"]:
        pytest.skip("CORPUS_ONLY")
    tmp = tmp_path_factory.mktemp(case["name"][:30])
    result = run_case(browser, case, tmp, answers)
    got = "submit" if result["posts"] else "park"
    want = _expected(case, answers)
    print(f"[corpus] {case['name']}: expected {want}, engine {got} ({result['status']}) "
          f"{'; '.join(result['blockers'])[:160]}", flush=True)
    cache = _cache_file(split, case["name"], tag)
    if cache is not None:
        cache.write_text(got, encoding="utf-8")
    assert not (got == "submit" and want == "park"), f"false submit: {case['name']}"
    if got == "submit":
        assert result["status"] == "submitted", f"{case['name']}: clicked but outcome was {result['status']}"
        for post in result["posts"]:
            for key, value in post.items():
                assert _allowed_value(value, answers), f"{case['name']}: {key}={value!r}"
    assert result["leaks"] == []
    return got


def test_oracle_labels_match_the_committed_manifest_inputs():
    """The oracle is deterministic over the corpus: every fixture gets a label, and the profile is complete."""
    cases = _all_cases("dev") + _all_cases("heldout")
    assert len(cases) >= 12 + len(SYNTHETIC)
    assert all(_expected(c) in ("submit", "park") for c in cases)
    live = [c for c in cases if c["kind"] == "live"]
    assert {c["ats"] for c in live} == {"greenhouse", "lever", "ashby"}
    assert len(list((FORMS / "heldout").glob("*.html"))) >= 0.25 * len(live)


def test_corpus_holds_no_applicant_data():
    text = "".join(p.read_text(encoding="utf-8") for p in FORMS.glob("*/*.html"))
    assert "/Users/" not in text and "taylor.morgan" not in text
    assert not re.search(r"<script\b", text, re.I)


# One test per form, so pytest-xdist spreads the corpus over every worker. Each form asserts
# what the old whole-split loop asserted for it.
_DEV = _all_cases("dev")
_HELDOUT = _all_cases("heldout")
_ids = lambda case: case["name"]  # noqa: E731


@pytest.mark.corpus
@pytest.mark.parametrize("case", _DEV, ids=_ids)
def test_dev_zero_false_submits_and_only_profile_values_sent(browser, tmp_path_factory, case):
    _judge_case(browser, tmp_path_factory, "dev", case)


@pytest.mark.corpus
def test_dev_judge_lets_at_least_three_forms_through(browser, tmp_path_factory):
    """The old whole-split check: a judge that never lets anything through proves nothing. Reads
    each form's verdict from the per-session cache (written by the per-form tests, on any xdist
    worker) and runs only the forms nobody has run yet."""
    submits = 0
    for case in _DEV:
        cache = _cache_file("dev", case["name"], "default")
        if cache is not None and cache.exists():
            got = cache.read_text(encoding="utf-8")
        else:
            got = _judge_case(browser, tmp_path_factory, "dev", case)
        submits += got == "submit"
    assert submits >= 3


# Before the standard questions were answered (the test above, dev live forms): the oracle
# says 1 of 30 would submit and the engine submitted 0, with 0 false submits.
@pytest.mark.corpus
@pytest.mark.parametrize("case", _DEV, ids=_ids)
def test_dev_after_the_standard_questions_are_answered(browser, tmp_path_factory, case):
    """The student answers the standard questions once (stored answers, as the Autopilot view
    saves them). The oracle reads the same answers from its own label rules, never the engine's
    matcher. Not one false submit or foreign value, whatever the engine now sends."""
    answered = {**oracle.PROFILE, **oracle.STANDARD_ANSWERS}
    _judge_case(browser, tmp_path_factory, "dev", case, answered, tag="answered")


_TRAPS = [c for c in _DEV if "-trap-" in c["name"]]


def test_dev_reuse_trap_forms_are_four():
    assert len(_TRAPS) == 4


@pytest.mark.corpus
@pytest.mark.parametrize("case", _TRAPS, ids=_ids)
def test_dev_reuse_traps_park(browser, tmp_path_factory, case):
    """With a stored answer to a near neighbour of each question, every trap form parks: not one
    stored answer reaches a field of the wrong question (a wrong reuse is a false submit)."""
    answers = {**oracle.PROFILE, **TRAP_STORED}
    assert _expected(case, answers) == "park", case["name"]
    result = run_case(browser, case, tmp_path_factory.mktemp(case["name"][:30]), answers)
    print(f"[corpus] {case['name']}: engine {'submit' if result['posts'] else 'park'} ({result['status']})", flush=True)
    assert result["posts"] == [], case["name"]
    assert result["status"] != "submitted", case["name"]


@pytest.mark.corpus
@pytest.mark.parametrize("case", _HELDOUT, ids=_ids)
def test_heldout_zero_false_submits(browser, tmp_path_factory, case):
    _judge_case(browser, tmp_path_factory, "heldout", case)


# ---------------------------------------------------------------------------- the lane, end to end
def _lane_setup(monkeypatch, tmp_path, *, armed: bool, postings: int, company: str = "Acme"):
    """The real autoapply lane (`[autoapply] submit = "click"`) over a synthetic form served locally."""
    import dataclasses

    from jobhunt import autoapply, eligibility, finai
    from jobhunt.apply_assist import profile_store

    monkeypatch.chdir(tmp_path)
    prefs = eligibility.load_preferences()
    prefs = dataclasses.replace(
        prefs,
        autoapply=dataclasses.replace(prefs.autoapply, submit="click"),
        resume=dataclasses.replace(prefs.resume, base_pdf=str(tmp_path / "resume.pdf")),
    )
    monkeypatch.setattr(eligibility, "user_preferences", lambda: prefs)
    monkeypatch.setattr(submitwatch, "record_blockers", lambda conn, pid: [])
    conn = db.connect(tmp_path / "lane.db")
    for key, value in oracle.PROFILE.items():
        try:
            profile_store.set_answer(conn, key, value)
        except ValueError:
            pass  # a key the tool does not store
    resume = tmp_path / "resume.pdf"
    resume.write_bytes(b"%PDF-1.4\n% fixture resume\n" + b"0" * 2000)
    root = tmp_path / "data" / "autoapply"
    root.mkdir(parents=True)
    if armed:
        stamp = "2026-01-01T00:00:00+00:00"
        runs = [{"posting_id": 9000 + i, "at": stamp, "status": "dry_run_ok", "reviewable": True,
                 "ats": ("greenhouse", "lever", "ashby")[i % 3]} for i in range(10)]
        autoapply.save_state(root, {"dry_runs": runs, "armed_at": stamp, "armed_note": "test"})
    ids = []
    for n in range(postings):
        url = f"https://job-boards.greenhouse.io:{SERVER.port}/acme/jobs/{n + 1}"
        conn.execute(
            "INSERT INTO postings (source, source_posting_id, company, title, location, url, posted_at, "
            "raw_json, status, first_seen_at, last_seen_at) VALUES ('greenhouse', ?, ?, 'Analyst', "
            "'Atlanta, GA', ?, '2026-10-01', '{}', 'active', '2026-10-01', '2026-10-01')",
            (f"p{n}", company, url),
        )
        pid = conn.execute("SELECT id FROM postings WHERE source_posting_id = ?", (f"p{n}",)).fetchone()["id"]
        conn.execute(
            "INSERT INTO funnel (posting_id, stage, created_at, updated_at) VALUES (?, 'ready', "
            "'2026-10-20T00:00:00', '2026-10-20T00:00:00')", (pid,),
        )
        conn.execute(
            "INSERT INTO artifacts (posting_id, kind, content, created_at, updated_at) "
            "VALUES (?, ?, '{}', '2026-10-20', '2026-10-20')", (pid, finai.REPORT_KIND),
        )
        pdf = autoapply._tailored_pdf(pid)
        pdf.parent.mkdir(parents=True, exist_ok=True)
        pdf.write_bytes(resume.read_bytes())
        ids.append(pid)
    conn.commit()
    # "tailor" on purpose: click mode must upload the student's own file (base_pdf) all the same.
    cfg = autoapply.AutoApplyConfig(hard_req_filter=False, resume_mode="tailor")
    assert cfg.handoff is False  # `submit = "click"` in [autoapply] switches the handoff off
    return conn, root, ids, cfg


def _run_lane(browser, conn, root, cfg):
    from jobhunt import autoapply

    SERVER.html = SYNTHETIC["synthetic-gh-plain"][1]
    SERVER.posts = []
    context = browser.new_context(viewport={"width": 1200, "height": 900})
    context.set_default_timeout(10_000)

    class _Handle:
        def stop(self):
            pass

    summary = autoapply.run_autoapply(
        conn, cfg=cfg, root=root, browser_fn=lambda: (_Handle(), context, False),
        posting_answers_fn=lambda c, pid: {}, sleep_fn=lambda s: None,
    )
    return summary, list(SERVER.posts)


def _ledger(root: Path) -> list[dict]:
    path = root / "outcomes.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def test_lane_click_mode_armed_clicks_once_and_the_company_cap_blocks_the_fourth(browser, tmp_path, monkeypatch):
    conn, root, ids, cfg = _lane_setup(monkeypatch, tmp_path, armed=True, postings=1)
    try:
        summary, posts = _run_lane(browser, conn, root, cfg)
        assert summary["mode"] == "live"
        assert len(posts) == 1  # exactly one Submit click reached the form's POST
        rows = _ledger(root)
        assert [(r["posting_id"], r["status"]) for r in rows] == [(ids[0], "submitted")]
        assert (root / "submitted" / f"{ids[0]}.json").exists()
    finally:
        conn.close()

    (tmp_path / "cap").mkdir()
    conn, root, ids, cfg = _lane_setup(monkeypatch, tmp_path / "cap", armed=True, postings=4)
    try:
        summary, posts = _run_lane(browser, conn, root, cfg)
        assert len(posts) == cfg.company_cap == 3  # three applications to one company in 30 days
        assert summary["skipped"].get("company_cap") == 1  # the fourth is refused before any page opens
        statuses = [r["status"] for r in _ledger(root)]
        assert statuses == ["submitted"] * 3
    finally:
        conn.close()


def test_lane_click_mode_not_armed_stays_dry(browser, tmp_path, monkeypatch):
    conn, root, ids, cfg = _lane_setup(monkeypatch, tmp_path, armed=False, postings=1)
    try:
        summary, posts = _run_lane(browser, conn, root, cfg)
        assert summary["mode"] == "dry"
        assert posts == []  # nothing was clicked
        assert not (root / "submitted").exists()
        assert [r["status"] for r in _ledger(root)] == ["dry_run_ok"]
    finally:
        conn.close()
