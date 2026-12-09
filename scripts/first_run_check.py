"""Outside judge for "a student goes from install to matched jobs".

Starts `jobhunt ui` on an empty home, drives the real web UI with Playwright the way a
student would (About you, resume, what you are looking for, Find jobs), times each step,
then checks GET /api/setup. It makes real, rate-limited requests to public job boards and
never applies to anything.

  python scripts/first_run_check.py                  # uses the installed `jobhunt` command
  python scripts/first_run_check.py --from-checkout  # uses `uv run python -m jobhunt`
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
POLL_SECONDS = 3

RESUME_HTML = """<html><body style="font-family: sans-serif; margin: 40px">
<h1>Sam Example</h1>
<p>sam.example@example.com | 555-010-0199 | Atlanta, GA</p>
<h2>Education</h2>
<p>Sample Tech University, B.S. Industrial Engineering, May 2027. GPA 3.5.</p>
<h2>Experience</h2>
<p><b>Process Improvement Intern</b>, Sample Manufacturing Co., Summer 2026.
Mapped a packaging line, cut changeover time by 12 percent, and built a Python
dashboard for weekly scrap and throughput.</p>
<h2>Projects</h2>
<p>Warehouse layout study: simulated pick routes and proposed a layout that shortened
average travel by 9 percent.</p>
<h2>Skills</h2>
<p>Python, SQL, Excel, Lean Six Sigma, CAD, simulation.</p>
</body></html>"""


class StepFailed(Exception):
    pass


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def http_get(url: str, timeout: float = 5.0) -> bytes:
    with urllib.request.urlopen(url, timeout=timeout) as resp:  # noqa: S310 - local URL
        return resp.read()


def descendants(pid: int) -> list[int]:
    """All child, grandchild... pids of pid (POSIX). The find-jobs worker runs in its own session, so a
    process-group kill alone would miss it."""
    out = subprocess.run(["ps", "-A", "-o", "pid=,ppid="], capture_output=True, text=True).stdout
    kids: dict[int, list[int]] = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 2 and all(p.isdigit() for p in parts):
            kids.setdefault(int(parts[1]), []).append(int(parts[0]))
    found: list[int] = []
    stack = [pid]
    while stack:
        for child in kids.get(stack.pop(), []):
            found.append(child)
            stack.append(child)
    return found


def stop_tree(proc: subprocess.Popen) -> None:
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
    else:
        pids = descendants(proc.pid) + [proc.pid]
        for sig in (signal.SIGTERM, signal.SIGKILL):
            for pid in reversed(pids):
                try:
                    os.kill(pid, sig)
                except OSError:
                    pass
            if sig == signal.SIGTERM:
                time.sleep(2)
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        pass


def ensure_spa() -> None:
    if (ROOT / "jobhunt/web/static/spa/index.html").exists():
        return
    npm = shutil.which("npm")
    if not npm:
        raise StepFailed("the web UI is not built and npm is not available (run `make ui-build`)")
    front = str(ROOT / "jobhunt/web/frontend")
    subprocess.run([npm, "--prefix", front, "ci"], check=True)
    subprocess.run([npm, "--prefix", front, "run", "build"], check=True)


def launch_browser(pw):
    try:
        return pw.chromium.launch(channel="chrome", headless=True)
    except Exception:  # noqa: BLE001 - no Chrome installed: use the bundled Chromium
        try:
            return pw.chromium.launch(headless=True)
        except Exception as exc:
            raise StepFailed(
                f"no browser: {exc}\nInstall one with `playwright install chromium`."
            ) from exc


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--from-checkout", action="store_true", help="run `uv run python -m jobhunt` from this checkout")
    ap.add_argument("--field", default="industrial")
    ap.add_argument("--timeout-min", type=float, default=20.0)
    ap.add_argument("--min-matched", type=int, default=1)
    ap.add_argument("--limit-boards", type=int, default=0,
                    help="cap boards per platform; 0 = all. Not supported by the product yet (see note).")
    ap.add_argument("--shots", default="first-run-shots", help="folder for one screenshot per step")
    args = ap.parse_args()

    if args.limit_boards:
        # The find-jobs worker (jobhunt/setup_state.py _run_pipeline) runs `jobhunt harvest` with no
        # board limit and reads no environment variable for one, so this cannot be passed through
        # without a product change. Say so rather than pretend.
        print(f"note: --limit-boards {args.limit_boards} ignored: the product cannot take a board limit from "
              "the web UI's find-jobs job; the full list will run.", file=sys.stderr)

    from playwright.sync_api import sync_playwright

    shots = Path(args.shots).resolve()
    shots.mkdir(parents=True, exist_ok=True)
    home = Path(tempfile.mkdtemp(prefix="jobhunt-first-run-"))
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    env = {**os.environ, "JOBHUNT_HOME": str(home), "PYTHONUNBUFFERED": "1"}
    env.pop("JOBHUNT_DB_PATH", None)
    env.pop("JOBHUNT_DEMO", None)
    if args.from_checkout:
        ensure_spa()
        cmd = ["uv", "run", "python", "-m", "jobhunt", "ui", "--no-open", "--port", str(port)]
        cwd = str(ROOT)
    else:
        exe = shutil.which("jobhunt")
        if not exe:
            print("FAIL: no `jobhunt` command on PATH (install it, or use --from-checkout)", file=sys.stderr)
            return 2
        cmd = [exe, "ui", "--no-open", "--port", str(port)]
        cwd = str(home)
    log_path = home / "server.log"
    timings: list[tuple[str, float]] = []
    last_shot = ""
    step_name = "start"
    server = None
    t_total = time.monotonic()

    try:
        with open(log_path, "w", encoding="utf-8") as log:
            server = subprocess.Popen(
                cmd, cwd=cwd, env=env, stdout=log, stderr=subprocess.STDOUT,
                start_new_session=os.name != "nt",
            )
            with sync_playwright() as pw:
                browser = launch_browser(pw)
                page = browser.new_context(viewport={"width": 1280, "height": 1000}).new_page()
                page.set_default_timeout(30_000)

                def shot(name: str) -> None:
                    nonlocal last_shot
                    path = shots / f"{len(timings) + 1:02d}-{name}.png"
                    try:
                        page.screenshot(path=str(path), full_page=True)
                        last_shot = str(path)
                    except Exception:  # noqa: BLE001 - a failed screenshot must not hide the real failure
                        pass

                def step(name: str):
                    class Timer:
                        def __enter__(self_inner):
                            nonlocal step_name
                            step_name = name
                            self_inner.t0 = time.monotonic()

                        def __exit__(self_inner, *exc):
                            shot(name.replace(" ", "-"))
                            if exc[0] is None:
                                timings.append((name, time.monotonic() - self_inner.t0))
                            return False
                    return Timer()

                with step("server starts"):
                    deadline = time.monotonic() + 180
                    while True:
                        if server.poll() is not None:
                            raise StepFailed(f"server exited early (code {server.returncode})")
                        try:
                            http_get(base + "/")
                            break
                        except Exception:  # noqa: BLE001
                            if time.monotonic() > deadline:
                                raise StepFailed("the server did not serve / within 180 s") from None
                            time.sleep(1)
                    page.goto(base + "/")

                with step("opens on Setup"):
                    try:
                        page.get_by_role("heading", name="Set up", exact=True).wait_for(timeout=20_000)
                    except Exception as exc:
                        raise StepFailed("the app did not open on the Setup view by itself") from exc

                with step("about you"):
                    for field, value in (
                        ("full_name", "Sam Example"), ("email", "sam.example@example.com"),
                        ("phone", "555-010-0199"), ("city", "Atlanta"), ("state", "GA"),
                        ("school", "Sample Tech University"), ("degree", "B.S."),
                        ("major", "Industrial Engineering"), ("earliest_start", "May 2027"),
                    ):
                        page.fill(f"#profile-{field}", value)
                    page.select_option("#profile-grad_month", index=5)
                    page.select_option("#profile-grad_year", label=str(time.localtime().tm_year + 1))
                    page.get_by_label("U.S. citizen or permanent resident").check()
                    page.get_by_role("button", name="Save about you").click()
                    page.get_by_text("Done").first.wait_for()
                    page.get_by_role("status").filter(has_text="Saved").first.wait_for()

                with step("resume upload"):
                    pdf = home / "resume.pdf"
                    helper = browser.new_page()
                    helper.set_content(RESUME_HTML)
                    helper.pdf(path=str(pdf))
                    helper.close()
                    page.set_input_files("#resume-file", str(pdf))
                    page.get_by_role("button", name="Upload resume").click()
                    page.get_by_text("Saved: ").wait_for()

                with step("what you want"):
                    page.select_option("#search-field", label=_field_label(page, args.field))
                    box = page.get_by_label("Internship")
                    if not box.is_checked():
                        box.check()
                    remote = page.get_by_label("Open to remote")
                    if not remote.is_checked():
                        remote.check()
                    page.get_by_role("button", name="Save what you're looking for").click()
                    page.get_by_role("status").filter(has_text="Saved").last.wait_for()

                with step("find jobs"):
                    button = page.get_by_role("button", name="Find jobs")
                    button.click()
                    deadline = time.monotonic() + args.timeout_min * 60
                    while True:
                        if server.poll() is not None:
                            raise StepFailed(f"server died during the search (code {server.returncode})")
                        body = page.locator("body").inner_text()
                        if "The search stopped before it finished" in body:
                            raise StepFailed("the page reports the search failed")
                        if page.get_by_role("button", name="Look again").count():
                            break
                        if time.monotonic() > deadline:
                            raise StepFailed(f"the job search did not finish in {args.timeout_min:g} minutes")
                        time.sleep(POLL_SECONDS)

                browser.close()

        step_name = "final API check"
        state = json.loads(http_get(base + "/api/setup"))
        jobs = state.get("jobs", {})
        problems = []
        if state.get("complete") is not True:
            problems.append(f"complete is {state.get('complete')!r}")
        if jobs.get("state") != "done":
            problems.append(f"jobs.state is {jobs.get('state')!r}")
        if int(jobs.get("matched", 0)) < args.min_matched:
            problems.append(f"jobs.matched {jobs.get('matched')} < {args.min_matched}")
        if problems:
            raise StepFailed("; ".join(problems))
    except StepFailed as exc:
        print(f"FAIL at step '{step_name}': {exc}", file=sys.stderr)
        print(f"last screenshot: {last_shot or '(none)'}", file=sys.stderr)
        _tail(log_path)
        return 1
    except Exception as exc:  # noqa: BLE001 - any Playwright timeout etc. is a failed step
        print(f"FAIL at step '{step_name}': {type(exc).__name__}: {str(exc).splitlines()[0] if str(exc) else ''}",
              file=sys.stderr)
        print(f"last screenshot: {last_shot or '(none)'}", file=sys.stderr)
        _tail(log_path)
        return 1
    finally:
        if server is not None:
            stop_tree(server)
        shutil.rmtree(home, ignore_errors=True)

    total = time.monotonic() - t_total
    print(f"{'step':<20}{'seconds':>10}")
    for name, secs in timings:
        print(f"{name:<20}{secs:>10.1f}")
    print(f"{'total':<20}{total:>10.1f}")
    print(f"found {jobs.get('found')}  matched {jobs.get('matched')}  (limit-boards: all)")
    print(f"screenshots: {shots}")
    return 0


def _field_label(page, field: str) -> str:
    """Label of the option whose id or label matches --field (the select shows labels)."""
    options = page.locator("#search-field option").evaluate_all(
        "els => els.map(e => [e.value, e.textContent])"
    )
    for value, label in options:
        if value == field:
            return label
    for value, label in options:
        if field.lower() in (label or "").lower():
            return label
    raise StepFailed(f"no field called {field!r}; choices: {[o[0] for o in options if o[0]]}")


def _tail(path: Path, lines: int = 15) -> None:
    try:
        tail = path.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:]
    except OSError:
        return
    if tail:
        print("server log (tail):", file=sys.stderr)
        print("\n".join(tail), file=sys.stderr)


if __name__ == "__main__":
    sys.exit(main())
