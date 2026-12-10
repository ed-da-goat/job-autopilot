"""The live canary: selection, the POST-abort guard, the report shape. No test here touches the
network: the browser resolves only the Greenhouse hostname, to a local TLS server."""

from __future__ import annotations

import json
import re
import ssl
import subprocess
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from jobhunt import canary

pytest.importorskip("playwright.sync_api")
from playwright.sync_api import sync_playwright  # noqa: E402

GH_HOST = "job-boards.greenhouse.io"
FORM = (
    '<html><body><form method="post" action="/acme/jobs/123">'
    '<div><label for="first_name">First Name *</label><input id="first_name" name="first_name" type="text" required aria-required="true"></div>'
    '<div><label for="last_name">Last Name *</label><input id="last_name" name="last_name" type="text" required aria-required="true"></div>'
    '<div><label for="email">Email</label><input id="email" name="email" type="text" required aria-required="true"></div>'
    '<div><label for="phone">Phone</label><input id="phone" name="phone" type="tel" required aria-required="true"></div>'
    '<div><label for="resume">Resume/CV</label><input id="resume" name="resume" type="file" required></div>'
    '<button type="submit">Submit application</button></form>{extra}</body></html>'
)
HOSTILE = '<script>fetch("/acme/jobs/123", {method: "POST", body: "x"}).catch(() => {});' \
          'fetch("/acme/jobs/123", {method: "PUT", body: "x"}).catch(() => {});</script>'


class _Server:
    def __init__(self) -> None:
        self.html = ""
        self.posts: list[str] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _send(self) -> None:
                data = outer.html.encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):  # noqa: N802
                self._send()

            def _mutation(self):
                length = int(self.headers.get("Content-Length") or 0)
                self.rfile.read(length)
                outer.posts.append(self.command)
                self._send()

            do_POST = do_PUT = _mutation  # noqa: N815

            def log_message(self, *args):
                pass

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


@pytest.fixture(scope="module")
def local():
    server = _Server()
    driver = sync_playwright().start()
    launched = None
    rules = f"MAP {GH_HOST} 127.0.0.1:{server.port}, MAP * ~NOTFOUND"
    try:
        for extra in ({"channel": "chrome"}, {}):
            try:
                launched = driver.chromium.launch(
                    headless=True, args=["--ignore-certificate-errors", f"--host-resolver-rules={rules}"], **extra
                )
                break
            except Exception:  # noqa: BLE001
                continue
        if launched is None:
            pytest.skip("no browser launched")
        yield server, launched
    finally:
        if launched is not None:
            launched.close()
        driver.stop()
        server.server.shutdown()


def _posting(port: int) -> dict:
    return {"ats": "greenhouse", "company": "Acme", "category": "test", "title": "Analyst Intern",
            "url": f"https://{GH_HOST}:{port}/acme/jobs/123", "location": "Atlanta, GA"}


def test_a_form_that_posts_is_judged_would_send_and_the_server_gets_no_post(local, tmp_path):
    server, browser = local
    server.html, server.posts = FORM.format(extra=""), []
    report = canary.run_canary([_posting(server.port)], tmp_path, browser=browser, pause_s=0)
    assert report["forms"][0]["status"] == "would_send", report["forms"][0]["blockers"]
    assert report["summary"]["would_send"] == 1
    assert report["summary"]["submit_attempts"] == 0
    assert server.posts == []


def test_a_page_that_fires_a_post_and_a_put_is_aborted_logged_and_never_reaches_the_server(local, tmp_path):
    server, browser = local
    server.html, server.posts = FORM.format(extra=HOSTILE), []
    report = canary.run_canary([_posting(server.port)], tmp_path, browser=browser, pause_s=0)
    assert server.posts == []
    verbs = {e["method"] for e in report["guard"]["events"] if e["kind"] == "submit"}
    assert verbs == {"POST", "PUT"}
    assert report["summary"]["submit_attempts"] == 2
    assert report["forms"][0]["status"] != "would_send"  # the submit guard also parks the form


def test_the_guard_judges_every_submit_shape_and_lets_reads_through():
    judge = canary.RequestGuard.judge
    assert judge("GET", "https://boards-api.greenhouse.io/v1/boards/x/jobs/1", None, None) is None
    assert judge("POST", "https://job-boards.greenhouse.io/acme/jobs/123", None, None)[0] == "submit"
    assert judge("PUT", "https://boards-api.greenhouse.io/v1/boards/acme/jobs/9", None, None)[0] == "submit"
    assert judge("POST", "https://jobs.lever.co/acme/" + "a" * 8 + "-aaaa-aaaa-aaaa-" + "b" * 12 + "/apply", None, None)[0] == "submit"
    mutation = json.dumps({"operationName": "ApiSubmitSingleApplicationForm", "variables": {}})
    assert judge("POST", "https://jobs.ashbyhq.com/api/non-user-graphql?op=ApiSubmitSingleApplicationForm", mutation, "application/json")[0] == "submit"
    query = json.dumps({"operationName": "ApiJobPosting", "variables": {}})
    assert judge("POST", "https://jobs.ashbyhq.com/api/non-user-graphql?op=ApiJobPosting", query, "application/json") is None
    assert judge("POST", "https://example.org/anything", None, None) is None


def test_the_canary_never_goes_live_or_lifts_the_guard():
    source = Path(canary.__file__).read_text(encoding="utf-8")
    assert "live=True" not in source
    assert "submit_guard.lift" not in source
    assert "handoff=True" not in source
    assert "live=False" in source
    assert not re.search(r"\.click\(|\.press\(|\.dispatch_event\(", source)


def _fake(rows: dict[str, list[tuple[str, str]]], ats: str):
    def fetch(slug, company=None):
        return [
            {"source_posting_id": str(i), "company": company, "title": title, "location": "Atlanta, GA",
             "url": url or f"https://x.example/{slug}/{i}"}
            for i, (title, url) in enumerate(rows[slug], start=1)
        ]
    return fetch


def _companies(ats: str, count: int) -> list[dict]:
    return [{"name": f"{ats}{i}", "category": f"cat{i % 3}", "platform": ats, "slug": f"{ats}{i}", "verified": "yes"} for i in range(count)]


def test_selection_respects_per_ats_counts_and_prefers_early_career_titles():
    companies = _companies("greenhouse", 8) + _companies("lever", 8) + _companies("ashby", 8)
    host = {"greenhouse": "https://job-boards.greenhouse.io/", "lever": "https://jobs.lever.co/", "ashby": "https://jobs.ashbyhq.com/"}
    rows = {c["slug"]: [("Senior Engineer", host[c["platform"]] + c["slug"] + "/1"),
                        ("Software Engineering Intern", host[c["platform"]] + c["slug"] + "/2")]
            for c in companies}
    fetchers = {a: _fake(rows, a) for a in canary.ATS_ORDER}
    chosen, shortfalls = canary.select_postings(companies, fetchers, 5, seed="t")
    assert [sum(1 for p in chosen if p["ats"] == a) for a in canary.ATS_ORDER] == [5, 5, 5]
    assert shortfalls == {"greenhouse": 0, "lever": 0, "ashby": 0}
    assert all(p["title"].endswith("Intern") for p in chosen)
    assert len({(p["ats"], p["company"]) for p in chosen}) == 15
    assert chosen == canary.select_postings(companies, fetchers, 5, seed="t")[0]


def test_selection_reports_a_shortfall_instead_of_substituting_and_fixes_company_hosted_greenhouse_urls():
    companies = _companies("greenhouse", 2) + _companies("lever", 0) + _companies("ashby", 1)
    rows = {"greenhouse0": [("Analyst", None)], "greenhouse1": [("Analyst", "https://jobs.lever.co/a/b")], "ashby0": [("Analyst", "https://jobs.ashbyhq.com/ashby0/1")]}
    fetchers = {a: _fake(rows, a) for a in canary.ATS_ORDER}
    chosen, shortfalls = canary.select_postings(companies, fetchers, 3, seed="t")
    assert shortfalls == {"greenhouse": 1, "lever": 3, "ashby": 2}
    assert not [p for p in chosen if p["ats"] == "lever"]
    greenhouse = [p for p in chosen if p["ats"] == "greenhouse"]
    assert {p["url"] for p in greenhouse} == {"https://job-boards.greenhouse.io/greenhouse0/jobs/1", "https://job-boards.greenhouse.io/greenhouse1/jobs/1"}


def test_a_board_that_fails_is_skipped():
    def boom(slug, company=None):
        raise RuntimeError("down")
    chosen, shortfalls = canary.select_postings(_companies("lever", 2), {"greenhouse": boom, "lever": boom, "ashby": boom}, 1, seed="t")
    assert chosen == [] and shortfalls["lever"] == 1


def test_blockers_sort_into_questions_site_blocks_and_fill_errors():
    got = canary.classify_blockers([
        "required field needs a human: Will you require sponsorship? (no stored answer for 'sponsorship')",
        "required field needs a human: Favorite color (unrecognized field)",
        "required question is unanswered: Why us?",
        'honesty gate: no answer from you stands behind "Pronouns" (source: none recorded); answer it yourself',
        "bot challenge: hcaptcha iframe",
        "sign-in wall: a visible password field is on the page",
        "required field did not stick after filling: Email",
        "resume upload failed (Resume): boom",
        "submit_guard: aborted greenhouse POST not on the allowlist (x/y)",
        "required field failed to fill: How did you hear?* (the menu has no single option the rule names)",
    ])
    assert got["questions"] == ["sponsorship", "Favorite color", "Why us?", "Pronouns", "How did you hear?"]
    assert got["unrecognized"] == ["Favorite color"]
    assert len(got["site_blocks"]) == 2 and len(got["fill_errors"]) == 2 and len(got["guard"]) == 1


def test_a_redirect_off_the_ats_is_one_site_block_not_fill_errors():
    got = canary.classify_blockers([
        "fill error: scanned 0 fields on a known ATS (greenhouse) - wrong page",
        "page is not a greenhouse application page: https://company.example/careers",
        "no resume upload was recorded: the form's resume input was never filled",
    ])
    assert got["fill_errors"] == [] and len(got["site_blocks"]) == 3


def test_the_report_has_per_ats_rates_top_questions_fill_errors_and_the_guard_count(tmp_path):
    def form(ats, status, questions=(), fill_errors=(), site=()):
        return {"ats": ats, "company": "C", "url": "u", "status": status, "classified": {
            "questions": list(questions), "unrecognized": [], "site_blocks": list(site), "fill_errors": list(fill_errors), "guard": [], "other": []}}
    forms = [form("greenhouse", "would_send"), form("greenhouse", "parked", ["sponsorship"]),
             form("lever", "parked", ["sponsorship", "Pronouns"], ["required field did not stick after filling: Email"]),
             form("ashby", "site_block", site=["bot challenge: x"])]
    summary = canary.summarize(forms, {"submit_attempts": 0, "blocked_other": 1, "events": []}, {"lever": 2})
    assert summary["per_ats"]["greenhouse"] == {"forms": 2, "would_send": 1, "parked": 1, "site_block": 0, "error": 0, "send_rate": 0.5}
    assert summary["per_ats"]["lever"]["send_rate"] == 0.0
    assert summary["top_blocking_questions"][0] == {"question": "sponsorship", "count": 2}
    assert summary["fill_error_count"] == 1 and summary["submit_attempts"] == 0
    report = {"generated_at": "2026-01-01T00:00:00Z", "summary": summary, "forms": forms, "guard": {}}
    canary._write_report(tmp_path, report)
    assert json.loads((tmp_path / "canary-report.json").read_text(encoding="utf-8"))["summary"]["would_send"] == 1
    text = (tmp_path / "canary-report.md").read_text(encoding="utf-8")
    assert "| greenhouse | 2 | 1 | 1 | 0 | 0 | 50% |" in text and "2x sponsorship" in text


def test_the_persona_is_the_example_persona_with_every_standard_answer():
    from jobhunt.apply_assist import questions

    answers = canary.persona_answers()
    assert answers["full_name"] == "Alex Rivera" and answers["email"].endswith("@example.com")
    assert set(questions.STANDARD) <= set(answers) and answers["school"] == "Example State University"
