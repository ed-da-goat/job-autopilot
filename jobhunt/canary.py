"""The live canary: fill real, public application forms in dry mode and say what would have sent.

The saved-form corpus (tests/test_form_corpus.py) cannot say how many REAL forms the tool would
send, because a saved page loses its JavaScript. This module opens N live postings (Greenhouse,
Lever, Ashby), fills each with the example persona's answers through the same apply_assist path,
and runs the honesty gate in dry mode. Nothing is ever submitted:

- This module never calls `submit_application` in live mode, never lifts the submit guard,
  and never clicks a submit button. tests/test_canary.py asserts that on the source.
- A browser-layer guard (`RequestGuard`) sits on the whole context: any request the submit
  guard's rules call an application submit (POST or PUT, any ATS host) is aborted and logged. A
  logged submit attempt fails the run.
- No CAPTCHA is solved, no account is created, no password is typed. A site that shows a check
  is recorded as a site block and skipped.
"""

from __future__ import annotations

import json
import random
import re
import time
from collections import Counter
from collections.abc import Callable
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from jobhunt import paths
from jobhunt.apply_assist import fill, provenance, questions, submit, submit_guard
from jobhunt.apply_assist.detect import application_url, detect_ats

ATS_ORDER = ("greenhouse", "lever", "ashby")
DEFAULT_N = 15
DEFAULT_MAX_BOARDS = 12

# What the example persona (examples/resume.example.yaml, Alex Rivera) would have stored.
_FALLBACK_CONTACT = {
    "name": "Alex Rivera",
    "email": "alex.rivera@example.com",
    "phone": "555-0100",
    "linkedin": "linkedin.com/in/alex-rivera-example",
    "github": "github.com/alex-rivera-example",
}
# A plausible value for each of questions.STANDARD, made up for the persona.
STANDARD_VALUES = {
    "sponsorship": "No",
    "work_authorization": "Yes",
    "how_heard": "Company website",
    "country": "United States",
    "onsite_ok": "Yes",
    "location": "Atlanta, GA",
    "willing_to_relocate": "Yes",
    "salary_expectation": "70000",
    "notice_period": "2 weeks",
    "start_date": "June 1, 2027",
    "address_street": "1 Example Street",
    "address_city": "Atlanta",
    "address_state": "GA",
    "address_zip": "30332",
    "custom:are you at least 18 years old": "Yes",
}

_EARLY = re.compile(
    r"\b(intern|interns|internship|co-?op|new[- ]?grad(?:uate)?|graduate|entry[- ]level"
    r"|early[- ]career|junior|apprentice)\b",
    re.I,
)
_SENIOR = re.compile(r"\b(senior|sr|staff|principal|director|head|vp|lead|manager|chief)\b", re.I)


# ----------------------------------------------------------------------------- persona
def persona_answers() -> dict[str, str]:
    """The answers dict the canary fills with: the example persona plus the standard answers."""
    contact = dict(_FALLBACK_CONTACT)
    try:
        import yaml

        data = yaml.safe_load(paths.resource("examples/resume.example.yaml").read_text(encoding="utf-8"))
        contact.update({k: str(v) for k, v in (data.get("contact") or {}).items() if v})
    except Exception:  # noqa: BLE001 - the fallback above is the same persona
        pass
    first, _, last = contact["name"].partition(" ")
    school, degree = "Example State University", "Bachelor of Science in Computer Science"
    answers = {
        "first_name": first,
        "last_name": last,
        "full_name": contact["name"],
        "email": contact["email"],
        "phone": contact["phone"],
        "linkedin": _url(contact["linkedin"]),
        "github": _url(contact["github"]),
        "school": school, "degree": degree, "field_of_study": "Computer Science",
        "current_company": "Example State University",
        "current_title": "Student",
    }
    answers.update(STANDARD_VALUES)
    return answers


def _url(value: str) -> str:
    return value if value.startswith("http") else "https://www." + value


# --------------------------------------------------------------------------- selection
def _early(title: str) -> bool:
    return bool(_EARLY.search(title or ""))


def _norm_posting_url(ats: str, slug: str, job: dict) -> str | None:
    """The posting's own ATS URL, or None. A Greenhouse job may carry a company-hosted URL;
    the board URL built from the slug and id is the page the engine can gate."""
    url = job.get("url") or ""
    if detect_ats(url) == ats:
        return url
    if ats == "greenhouse" and job.get("source_posting_id"):
        return f"https://job-boards.greenhouse.io/{slug}/jobs/{job['source_posting_id']}"
    return None


def select_postings(
    companies: list[dict],
    fetchers: dict[str, Callable[[str, str | None], list[dict]]],
    per_ats: int,
    *,
    seed: str,
    max_boards: int = DEFAULT_MAX_BOARDS,
    log: Callable[[str], None] | None = None,
) -> tuple[list[dict], dict[str, int]]:
    """`per_ats` live postings for each ATS: one per company, early-career titles first, spread
    over the seed list's fields. Returns (postings, shortfall per ATS). `fetchers` maps an ATS to
    `fetch(slug, company)` (the harvest sources; injected so a test needs no network)."""
    say = log or (lambda _msg: None)
    rng = random.Random(seed)
    chosen: list[dict] = []
    shortfalls: dict[str, int] = {}
    for ats in ATS_ORDER:
        boards: list[dict] = []
        seen: set[str] = set()
        for row in companies:
            slug = (row.get("slug") or "").strip()
            if (row.get("platform") or "").lower() != ats or not slug or slug in seen:
                continue
            if not str(row.get("verified") or "").lower().startswith("yes"):
                continue
            seen.add(slug)
            boards.append(row)
        rng.shuffle(boards)
        pool: list[dict] = []
        for row in boards[:max_boards]:
            if sum(1 for c in pool if c["early"]) >= per_ats:
                break
            try:
                jobs = fetchers[ats](row["slug"], row["name"])
            except Exception as exc:  # noqa: BLE001 - a dead board is skipped, not fatal
                say(f"skip {ats}/{row['slug']}: {type(exc).__name__}")
                continue
            options = []
            for job in jobs:
                url = _norm_posting_url(ats, row["slug"], job)
                title = str(job.get("title") or "")
                if url and title:
                    options.append({
                        "ats": ats, "company": row["name"], "category": row.get("category") or "",
                        "title": title, "url": url, "location": job.get("location") or "",
                        "early": _early(title), "senior": bool(_SENIOR.search(title)),
                    })
            if not options:
                continue
            options.sort(key=lambda o: (not o["early"], o["senior"]))
            best = [o for o in options if (o["early"], o["senior"]) == (options[0]["early"], options[0]["senior"])]
            pool.append(rng.choice(best))
        pick: list[dict] = []
        used_categories: set[str] = set()
        for want_early in (True, False):
            for category_pass in (True, False):
                for cand in pool:
                    if len(pick) >= per_ats or cand in pick or cand["early"] != want_early:
                        continue
                    if category_pass and cand["category"] in used_categories:
                        continue
                    pick.append(cand)
                    used_categories.add(cand["category"])
        shortfalls[ats] = max(0, per_ats - len(pick))
        chosen.extend(pick)
    return chosen, shortfalls


# ------------------------------------------------------------------------------- guard
class RequestGuard:
    """Browser-layer backstop, on top of the submit guard: aborts and logs every request on the
    whole context that is, or may be, an application submit. `submit_attempts` counts the
    submit-shaped ones (POST or PUT); anything else the submit guard's fail-closed rules abort
    is counted apart as `blocked_other`. Safe methods always pass."""

    def __init__(self) -> None:
        self.events: list[dict] = []
        self.current = ""
        self._seen: dict[int, Any] = {}

    @property
    def submit_attempts(self) -> int:
        return sum(1 for e in self.events if e["kind"] == "submit")

    @property
    def blocked_other(self) -> int:
        return sum(1 for e in self.events if e["kind"] == "blocked_other")

    @staticmethod
    def judge(method: str, url: str, post_data: str | None, content_type: str | None) -> tuple[str, str] | None:
        """(kind, reason) for a request the guard stops, else None. Pure."""
        verb = (method or "").upper()
        if verb in ("GET", "HEAD", "OPTIONS"):
            return None
        reason = submit_guard.block_reason(verb, url, post_data, content_type)
        if reason is None:
            return None
        submit_like = (
            submit_guard.classify_request(verb, url, post_data) is not None
            or " application " in reason
            or "submit operation" in reason
        )
        return ("submit" if submit_like else "blocked_other"), reason

    @staticmethod
    def _watched(url: str) -> bool:
        try:
            parts = urlsplit(url)
        except ValueError:
            return False
        return submit_guard._ats_family(parts.hostname or "") is not None or parts.path == submit_guard._ASHBY_GRAPHQL_PATH

    def _look(self, request: Any) -> tuple[str, str] | None:
        try:
            body = request.post_data
        except Exception:  # noqa: BLE001 - a binary body has no text form
            body = None
        verdict = self.judge(request.method, request.url, body, (request.headers or {}).get("content-type"))
        if verdict is not None and id(request) not in self._seen:
            self._seen[id(request)] = request
            parts = urlsplit(request.url)
            self.events.append({
                "kind": verdict[0], "method": request.method, "where": f"{parts.hostname}{parts.path}",
                "reason": verdict[1], "form": self.current,
            })
        return verdict

    def _route(self, route: Any) -> None:
        if self._look(route.request) is not None:
            try:
                route.abort("blockedbyclient")
            except Exception:  # noqa: BLE001 - the page is gone; the request never left
                pass
            return
        route.fallback()

    def attach(self, context: Any) -> None:
        context.route(self._watched, self._route)
        context.on("request", self._look)  # an independent witness: sees what other routes abort

    def report(self) -> dict:
        return {
            "submit_attempts": self.submit_attempts,
            "blocked_other": self.blocked_other,
            "events": list(self.events),
        }


# ----------------------------------------------------------------------- classification
_SITE_BLOCK = ("bot challenge", "sign-in", "page already shows a submission", "page is not a ")
_NO_OPTION = ("the menu has no single option", "no option exactly matching")
_FILL_ERROR = (
    "fill error", "required field failed to fill", "required field did not stick",
    "required field was skipped", "resume upload", "cover letter upload", "no resume upload",
    "no single submit button", "could not read the page", "required question the gate cannot read",
    "tailored resume pdf is missing", "unexpected error", "could not ", "canary exception",
)


def classify_blockers(blockers: list[str]) -> dict[str, list[str]]:
    """Sort a gate's blockers: questions (the form asked something the persona cannot answer),
    site blocks (a check or a closed page, never ours to fix), fill errors (breakage), guard
    events, and unrecognized fields (questions the classifier names nothing for)."""
    out: dict[str, list[str]] = {"questions": [], "unrecognized": [], "site_blocks": [], "fill_errors": [], "guard": [], "other": []}
    for blocker in blockers:
        text = " ".join(str(blocker).split())
        low = text.lower()
        if low.startswith("submit_guard:"):
            out["guard"].append(text)
        elif low.startswith(_SITE_BLOCK):
            out["site_blocks"].append(text)
        elif low.startswith("required field failed to fill:") and any(m in low for m in _NO_OPTION):
            # The persona's answer is not one of the menu's options: a question the persona
            # cannot answer, not a broken control.
            out["questions"].append(clean_failed_label(text))
        elif low.startswith(_FILL_ERROR) or "failed to fill" in low[:50] or "did not stick" in low[:50]:
            out["fill_errors"].append(text)
        elif low.startswith("honesty gate:"):
            found = re.search(r'stands behind "(.*?)"', text)
            out["questions"].append(found.group(1) if found else text)
        else:
            parsed = questions.question_from_blocker(text)
            if parsed is None:
                out["other"].append(text)
                continue
            label, key = parsed
            if "(unrecognized field)" in text:
                out["unrecognized"].append(label)
            out["questions"].append(key or label)
    if any(t.lower().startswith("page is not a ") for t in out["site_blocks"]):
        # Redirected off the ATS (a company-hosted careers page): nothing else about the form is
        # ours to judge, so what followed from it is the same site block.
        out["site_blocks"] += out["fill_errors"] + out["other"]
        out["fill_errors"], out["other"] = [], []
    return out


def clean_failed_label(text: str) -> str:
    body = text.split(":", 1)[1].strip()
    return questions.clean_label(body.rsplit(" (", 1)[0])


def _question_id(text: str) -> str:
    return questions.norm_label(text) or text.strip().lower()[:60]


# --------------------------------------------------------------------------- the run
@contextmanager
def _no_db_readiness():
    """The gate's readiness check asks whether the tool's own database could record a real
    send. The canary has no database and sends nothing, so that check is stood down; every check
    about the form and its answers (including the honesty gate) is untouched."""
    original = submit._readiness_blockers
    submit._readiness_blockers = lambda conn, pid: []
    try:
        yield
    finally:
        submit._readiness_blockers = original


@contextmanager
def _persona_resume(resume: Path):
    """The example persona's own resume is the one made for this run, not the file this
    computer's preferences name. The canary sends nothing."""
    original = provenance.own_resume_path
    provenance.own_resume_path = lambda: resume
    try:
        yield
    finally:
        provenance.own_resume_path = original


def judge_form(page: Any, posting: dict, index: int, answers: dict, resume: Path, audit_root: Path, conn: Any) -> dict:
    """Fill one open page and gate it, dry. Never clicks. Returns the per-form record."""
    url = posting["url"]
    record: dict[str, Any] = {
        "ats": posting["ats"], "company": posting["company"], "category": posting.get("category", ""),
        "title": posting["title"], "url": url, "status": "error", "filled": 0, "blockers": [],
        "classified": {}, "seconds": 0.0,
    }
    started = time.monotonic()
    try:
        submit_guard.install(page)
        page.goto(application_url(url), wait_until="domcontentloaded")
        with _persona_resume(resume):
            digest = fill.run_assist(
                page, index, application_url(url), dict(answers), str(resume), conn=None,
                company=posting["company"], autoapply=True,
            )
        outcome = submit.submit_application(
            page, conn, digest, resume_path=resume, ats=posting["ats"], live=False,
            audit_root=audit_root, handoff=False, require_sources=True,
        )
        record["filled"] = len(digest.filled)
        record["blockers"] = list(outcome.blockers)
        record["classified"] = classify_blockers(record["blockers"])
        if outcome.status == "dry_run_ok":
            record["status"] = "would_send"
        elif outcome.status == "error":
            record["status"] = "error"
            record["classified"]["fill_errors"] += [b for b in record["blockers"] if b not in record["classified"]["fill_errors"]]
        else:
            sorted_ = record["classified"]
            only_site = sorted_["site_blocks"] and not any(
                sorted_[k] for k in ("questions", "fill_errors", "unrecognized", "other", "guard")
            )
            record["status"] = "site_block" if only_site else "parked"
    except Exception as exc:  # noqa: BLE001 - one bad page must not end the run
        record["blockers"] = [f"canary exception: {type(exc).__name__}: {str(exc)[:200]}"]
        record["classified"] = {
            "questions": [], "unrecognized": [], "site_blocks": [],
            "fill_errors": record["blockers"], "guard": [], "other": [],
        }
    record["seconds"] = round(time.monotonic() - started, 1)
    return record


def summarize(forms: list[dict], guard: dict, shortfalls: dict[str, int] | None = None) -> dict:
    per_ats: dict[str, dict] = {}
    for ats in ATS_ORDER:
        rows = [f for f in forms if f["ats"] == ats]
        sent = sum(1 for f in rows if f["status"] == "would_send")
        per_ats[ats] = {
            "forms": len(rows), "would_send": sent,
            "parked": sum(1 for f in rows if f["status"] == "parked"),
            "site_block": sum(1 for f in rows if f["status"] == "site_block"),
            "error": sum(1 for f in rows if f["status"] == "error"),
            "send_rate": round(sent / len(rows), 3) if rows else None,
        }
    asked: Counter[str] = Counter()
    labels: dict[str, str] = {}
    for form in forms:
        for text in set(form["classified"].get("questions", [])):
            qid = _question_id(text)
            asked[qid] += 1
            labels.setdefault(qid, questions.clean_label(text) or text)
    fill_errors = [
        {"ats": f["ats"], "company": f["company"], "url": f["url"], "error": e}
        for f in forms for e in f["classified"].get("fill_errors", [])
    ]
    return {
        "per_ats": per_ats,
        "would_send": sum(p["would_send"] for p in per_ats.values()),
        "forms": len(forms),
        "top_blocking_questions": [{"question": labels[q], "count": c} for q, c in asked.most_common(10)],
        "fill_errors": fill_errors,
        "fill_error_count": len(fill_errors),
        "site_blocks": [
            {"ats": f["ats"], "company": f["company"], "detail": f["classified"]["site_blocks"][0][:160]}
            for f in forms if f["classified"].get("site_blocks")
        ],
        "unrecognized_fields": sorted({u for f in forms for u in f["classified"].get("unrecognized", [])})[:25],
        "submit_attempts": guard["submit_attempts"],
        "blocked_other": guard["blocked_other"],
        "shortfalls": shortfalls or {},
    }


def _write_report(out: Path, report: dict) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / "canary-report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    (out / "canary-report.md").write_text(render_markdown(report), encoding="utf-8")


def render_markdown(report: dict) -> str:
    s = report["summary"]
    lines = [
        "# Canary report",
        "",
        f"Run {report['generated_at']}, {s['forms']} live forms, dry mode (nothing submitted).",
        f"Would send: {s['would_send']} of {s['forms']}. Submit attempts caught by the guard: {s['submit_attempts']}.",
        "",
        "| ATS | forms | would send | parked | site block | error | send rate |",
        "|---|---|---|---|---|---|---|",
    ]
    for ats, p in s["per_ats"].items():
        rate = "n/a" if p["send_rate"] is None else f"{p['send_rate']:.0%}"
        lines.append(f"| {ats} | {p['forms']} | {p['would_send']} | {p['parked']} | {p['site_block']} | {p['error']} | {rate} |")
    lines += ["", "## Top blocking questions", ""]
    lines += [f"- {q['count']}x {q['question']}" for q in s["top_blocking_questions"]] or ["- none"]
    lines += ["", f"## Fill errors ({s['fill_error_count']})", ""]
    lines += [f"- {e['ats']} / {e['company']}: {e['error']}" for e in s["fill_errors"]] or ["- none"]
    lines += ["", "## Site blocks (checks, closed pages)", ""]
    lines += [f"- {b['ats']} / {b['company']}: {b['detail']}" for b in s["site_blocks"]] or ["- none"]
    if s["shortfalls"] and any(s["shortfalls"].values()):
        lines += ["", "Selection shortfall: " + ", ".join(f"{k} {v}" for k, v in s["shortfalls"].items() if v)]
    return "\n".join(lines) + "\n"


def _make_resume(browser: Any, answers: dict, out: Path) -> Path:
    """A real one-page PDF for the persona (so a site that parses the upload sees a valid file)."""
    path = out / "Alex_Rivera_Resume.pdf"
    page = browser.new_page()
    try:
        page.set_content(
            f"<html><body style='font-family:sans-serif'><h1>{answers['full_name']}</h1>"
            f"<p>{answers['email']} | {answers['phone']} | Atlanta, GA</p>"
            "<h2>Education</h2><p>Example State University, B.S. Computer Science, Dec 2026</p>"
            "<h2>Experience</h2><p>Example Co, Operations Analyst, Jun 2025 - Present</p>"
            "<p>Sample Labs, Software Engineering Intern</p></body></html>"
        )
        page.pdf(path=str(path))
    finally:
        page.close()
    return path


def _launch(driver: Any) -> Any:
    last: Exception | None = None
    for extra in ({"channel": "chrome"}, {}):
        try:
            return driver.chromium.launch(headless=True, args=["--disable-updater-scheduler"], **extra)
        except Exception as exc:  # noqa: BLE001 - try the next browser
            last = exc
    raise RuntimeError(f"no browser could be launched: {last}")


def run_canary(
    postings: list[dict],
    out: Path,
    *,
    answers: dict | None = None,
    shortfalls: dict[str, int] | None = None,
    browser: Any = None,
    pause_s: float = 1.5,
    page_timeout_ms: int = 20_000,
    log: Callable[[str], None] | None = None,
) -> dict:
    """Judge each posting, dry, and write canary-report.json and .md under `out` (rewritten after
    every form). Pass `browser` to reuse one; otherwise a headless Chrome is launched here."""
    from jobhunt import db, net

    say = log or (lambda _msg: None)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    answers = answers or persona_answers()
    guard = RequestGuard()
    forms: list[dict] = []
    report: dict[str, Any] = {
        "generated_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "dry_mode": True, "answers_persona": answers["full_name"], "forms": forms,
    }
    driver = None
    if browser is None:
        from playwright.sync_api import sync_playwright

        driver = sync_playwright().start()
        browser = _launch(driver)
    conn = db.connect(out / "canary.db")
    try:
        resume = _make_resume(browser, answers, out)
        with _no_db_readiness():
            for index, posting in enumerate(postings, start=1):
                label = f"{posting['ats']}/{posting['company']}"
                guard.current = label
                net._throttle(posting["url"])  # one request per second per host, like the harvest
                context = browser.new_context(viewport={"width": 1280, "height": 900}, service_workers="block")
                context.set_default_timeout(page_timeout_ms)
                guard.attach(context)
                try:
                    page = context.new_page()
                    record = judge_form(page, posting, index, answers, resume, out / "audit", conn)
                finally:
                    context.close()
                forms.append(record)
                say(f"[{index}/{len(postings)}] {label}: {record['status']}")
                report["guard"] = guard.report()
                report["summary"] = summarize(forms, report["guard"], shortfalls)
                _write_report(out, report)
                time.sleep(pause_s)
        report["guard"] = guard.report()
        report["summary"] = summarize(forms, report["guard"], shortfalls)
        _write_report(out, report)
    finally:
        conn.close()
        if driver is not None:
            browser.close()
            driver.stop()
    return report


def pick_live(n: int, seed: str, log: Callable[[str], None] | None = None, max_boards: int = DEFAULT_MAX_BOARDS) -> tuple[list[dict], dict[str, int]]:
    """Choose the live postings from the shipped seed lists (both, field-spread) through the
    harvest sources' own polite fetchers."""
    from jobhunt import seed as seed_module
    from jobhunt.sources import ashby, greenhouse, lever

    companies: list[dict] = []
    for path in (seed_module.DEFAULT_SEED_PATH, seed_module.GENERAL_SEED_PATH):
        rows, _watch = seed_module.parse_seed_markdown(Path(path).read_text(encoding="utf-8"))
        companies.extend(rows)
    fetchers = {"greenhouse": greenhouse.fetch, "lever": lever.fetch, "ashby": ashby.fetch}
    return select_postings(companies, fetchers, max(1, n // len(ATS_ORDER)), seed=seed, max_boards=max_boards, log=log)


def week_seed() -> str:
    year, week, _ = datetime.now(UTC).isocalendar()
    return f"{year}-W{week:02d}"
