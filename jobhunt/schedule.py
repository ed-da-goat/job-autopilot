"""Daily run of the apply lane for an installed program, on macOS, Windows and Linux.

install(time) / remove() / status(). No admin rights: a user LaunchAgent, a per-user scheduled
task, or a crontab line. The scheduled run is `jobhunt autoapply run`; it opens Chrome in view
when the student is logged in, so the computer must be on and awake at that time.
"""

from __future__ import annotations

import os
import plistlib
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

from jobhunt import paths

LABEL = "com.jobautopilot.daily"
TASK_NAME = "JobAutopilot daily"
CRON_MARKER = "# jobautopilot-daily"
LOG_REL = "data/autopilot-schedule.log"
_TIME = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


class ScheduleError(RuntimeError):
    """The OS refused or the input was bad; the message is a plain sentence."""


def parse_time(value: object) -> tuple[int, int]:
    match = _TIME.match(value) if isinstance(value, str) else None
    if not match:
        raise ScheduleError("Time must look like 19:00 (24-hour HH:MM).")
    return int(match.group(1)), int(match.group(2))


def how() -> str:
    if sys.platform == "darwin":
        return "launchd"
    if sys.platform.startswith("win") or os.name == "nt":
        return "task-scheduler"
    return "cron"


def program() -> list[str]:
    """argv that starts the installed `jobhunt` (absolute path)."""
    exe_name = "jobhunt.exe" if how() == "task-scheduler" else "jobhunt"
    beside = Path(sys.executable).parent / exe_name
    if beside.is_file():
        return [str(beside)]
    found = shutil.which("jobhunt")
    if found:
        return [str(Path(found).resolve())]
    return [sys.executable, "-m", "jobhunt"]


def _run(argv: list[str], input_text: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(argv, input=input_text, capture_output=True, text=True, check=False)


def plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def _log() -> Path:
    log = paths.home() / LOG_REL
    log.parent.mkdir(parents=True, exist_ok=True)
    return log


# --- macOS ------------------------------------------------------------------------------------


def _launchd_install(hour: int, minute: int) -> None:
    home = paths.home()
    log = str(_log())
    body = {
        "Label": LABEL,
        "ProgramArguments": [*program(), "autoapply", "run"],
        "EnvironmentVariables": {"JOBHUNT_HOME": str(home)},
        "WorkingDirectory": str(home),
        "StartCalendarInterval": {"Hour": hour, "Minute": minute},
        "StandardOutPath": log,
        "StandardErrorPath": log,
    }
    path = plist_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    domain = f"gui/{os.getuid()}"
    _run(["launchctl", "bootout", f"{domain}/{LABEL}"])  # unload before reload; fails harmlessly if absent
    path.write_bytes(plistlib.dumps(body))
    result = _run(["launchctl", "bootstrap", domain, str(path)])
    if result.returncode != 0:
        _run(["launchctl", "unload", str(path)])
        result = _run(["launchctl", "load", "-w", str(path)])
        if result.returncode != 0:
            raise ScheduleError("The daily run could not be turned on (launchctl refused).")


def _launchd_remove() -> None:
    path = plist_path()
    result = _run(["launchctl", "bootout", f"gui/{os.getuid()}/{LABEL}"])
    if result.returncode != 0 and path.exists():
        _run(["launchctl", "unload", str(path)])
    path.unlink(missing_ok=True)


# --- Windows ----------------------------------------------------------------------------------


def _task_command() -> str:
    return " ".join(f'\\"{part}\\"' if " " in part or i == 0 else part for i, part in enumerate([*program(), "autoapply", "run"]))


def _task_install(hour: int, minute: int) -> None:
    argv = [
        "schtasks", "/Create", "/SC", "DAILY", "/ST", f"{hour:02d}:{minute:02d}",
        "/TN", TASK_NAME, "/TR", _task_command(), "/F",
    ]
    if _run(argv).returncode != 0:
        raise ScheduleError("The daily run could not be turned on (Task Scheduler refused).")


def _task_remove() -> None:
    _run(["schtasks", "/Delete", "/TN", TASK_NAME, "/F"])


# --- Linux ------------------------------------------------------------------------------------


def _crontab_lines() -> list[str]:
    result = _run(["crontab", "-l"])
    if result.returncode != 0:
        return []
    return [line for line in result.stdout.splitlines() if CRON_MARKER not in line]


def _cron_write(lines: list[str]) -> None:
    text = "\n".join(lines) + ("\n" if lines else "")
    if _run(["crontab", "-"], input_text=text).returncode != 0:
        raise ScheduleError("The daily run could not be turned on (crontab refused).")


def _cron_install(hour: int, minute: int) -> None:
    command = " ".join(shlex.quote(part) for part in [*program(), "autoapply", "run"])
    line = (
        f"{minute} {hour} * * * JOBHUNT_HOME={shlex.quote(str(paths.home()))} {command} "
        f">> {shlex.quote(str(_log()))} 2>&1 {CRON_MARKER}"
    )
    _cron_write([*_crontab_lines(), line])


def _cron_remove() -> None:
    kept = _crontab_lines()
    if _run(["crontab", "-l"]).returncode == 0:
        _cron_write(kept)


# --- public -----------------------------------------------------------------------------------


def install(time: str) -> None:
    hour, minute = parse_time(time)
    {"launchd": _launchd_install, "task-scheduler": _task_install, "cron": _cron_install}[how()](hour, minute)


def remove() -> None:
    {"launchd": _launchd_remove, "task-scheduler": _task_remove, "cron": _cron_remove}[how()]()


def status() -> dict:
    kind = how()
    if kind == "launchd":
        installed = plist_path().is_file()
    elif kind == "task-scheduler":
        installed = _run(["schtasks", "/Query", "/TN", TASK_NAME]).returncode == 0
    else:
        result = _run(["crontab", "-l"])
        installed = result.returncode == 0 and CRON_MARKER in result.stdout
    return {"installed": installed, "how": kind}
