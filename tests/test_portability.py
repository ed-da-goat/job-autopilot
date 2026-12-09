"""Local stand-in for Windows: the package must import with POSIX-only APIs gone."""

from __future__ import annotations

import subprocess
import sys
import textwrap
from pathlib import Path

SCRIPT = textwrap.dedent(
    """
    import importlib, os, pkgutil, signal, sys

    for name in ("fcntl", "termios", "pwd", "grp", "resource"):
        sys.modules[name] = None
    if hasattr(os, "killpg"):
        del os.killpg
    if hasattr(signal, "SIGKILL"):
        del signal.SIGKILL

    import jobhunt

    failures = []
    for info in pkgutil.walk_packages(jobhunt.__path__, "jobhunt."):
        if info.name.startswith("jobhunt.web.frontend"):
            continue
        try:
            importlib.import_module(info.name)
        except Exception as exc:  # noqa: BLE001
            failures.append(f"{info.name}: {type(exc).__name__}: {exc}")
    if failures:
        print("\\n".join(failures))
        sys.exit(1)
    """
)


def test_package_imports_without_posix_only_modules() -> None:
    proc = subprocess.run(
        [sys.executable, "-c", SCRIPT],
        capture_output=True,
        encoding="utf-8",
        timeout=300,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_no_os_kill_zero_probe_outside_procutil():
    """`os.kill(pid, 0)` sends Ctrl+C to the whole console on Windows (signal 0 is
    CTRL_C_EVENT there) and aborted the Windows test run. Use procutil.pid_alive."""
    root = Path(__file__).resolve().parent.parent
    offenders = []
    for path in [*(root / "jobhunt").rglob("*.py"), *(root / "tests").rglob("*.py")]:
        if "frontend" in path.parts or path.name in ("procutil.py", "test_portability.py"):
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if "os.kill(" in line and ", 0)" in line:
                offenders.append(f"{path.relative_to(root)}:{number}")
    assert not offenders, offenders
