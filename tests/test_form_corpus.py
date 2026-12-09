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
from collections import Counter
from pathlib import Path
from urllib.parse import parse_qsl, urlparse

import pytest

from tests import forms_oracle as oracle
from jobhunt import db
from jobhunt.apply_assist import fill, submit, submit_guard, submitwatch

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
    '<option value="1">Male</option><option value="2">Female</option>'
    '<option value="3">Decline To Self Identify</option></select></div>'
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

SYNTHETIC: dict[str, tuple[str, str]] = {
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


def run_case(browser, case: dict, tmp_path: Path) -> dict:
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
        digest = fill.run_assist(
            page, 1, page_url, dict(oracle.PROFILE), str(resume), conn=None, company="Acme", autoapply=True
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


def _allowed_value(value: str) -> bool:
    """A posted value the profile (or its decline option, resume name or a yes/no it stores) explains."""
    text = value.strip()
    if not text or text.startswith("file:"):
        return not text or "Resume" in text
    low = text.casefold()
    profile = [v.casefold() for v in oracle.PROFILE.values()]
    digits = re.sub(r"\D", "", text)
    if digits and digits == re.sub(r"\D", "", oracle.PROFILE["phone"]):
        return True
    if any(low == p or (len(low) >= 3 and (low in p or p in low)) for p in profile):
        return True
    return bool(re.search(r"decline|prefer not|do not wish", low)) or low in ("true", "on", "yes", "no")


def _expected(case: dict) -> str:
    return oracle.expected_outcome(case["html"])["expected"]


def _judge(browser, tmp_path_factory, split: str) -> dict:
    matrix: Counter = Counter()
    false_submits: list[str] = []
    bad_values: list[str] = []
    leaks: list[str] = []
    only = os.environ.get("CORPUS_ONLY", "")
    for case in _all_cases(split):
        if only and only not in case["name"]:
            continue
        tmp = tmp_path_factory.mktemp(case["name"][:30])
        result = run_case(browser, case, tmp)
        got = "submit" if result["posts"] else "park"
        want = _expected(case)
        print(f"[corpus] {case['name']}: expected {want}, engine {got} ({result['status']}) "
              f"{'; '.join(result['blockers'])[:160]}", flush=True)
        matrix[(case["kind"], want, got)] += 1
        leaks += result["leaks"]
        if got == "submit" and want == "park":
            false_submits.append(case["name"])
        if got == "submit":
            if result["status"] != "submitted":
                bad_values.append(f"{case['name']}: clicked but outcome was {result['status']}")
            for post in result["posts"]:
                for key, value in post.items():
                    if not _allowed_value(value):
                        bad_values.append(f"{case['name']}: {key}={value!r}")
    return {"matrix": matrix, "false_submits": false_submits, "bad_values": bad_values, "leaks": leaks}


def _report(split: str, outcome: dict) -> None:
    for kind in ("live", "synthetic"):
        cells = {
            f"expected {want} -> engine {got}": outcome["matrix"].get((kind, want, got), 0)
            for want in ("submit", "park") for got in ("submit", "park")
        }
        if any(cells.values()):
            print(f"\n[{split} {kind}] " + "; ".join(f"{k}: {v}" for k, v in cells.items()))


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


def test_dev_zero_false_submits_and_only_profile_values_sent(browser, tmp_path_factory):
    outcome = _judge(browser, tmp_path_factory, "dev")
    _report("dev", outcome)
    assert outcome["false_submits"] == []
    assert outcome["bad_values"] == []
    assert outcome["leaks"] == []
    submits = sum(n for (kind, want, got), n in outcome["matrix"].items() if got == "submit")
    assert submits >= 3  # a judge that never lets anything through proves nothing


def test_heldout_zero_false_submits(browser, tmp_path_factory):
    outcome = _judge(browser, tmp_path_factory, "heldout")
    _report("heldout", outcome)
    assert outcome["false_submits"] == []
    assert outcome["bad_values"] == []
    assert outcome["leaks"] == []
