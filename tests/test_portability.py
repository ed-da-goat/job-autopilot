"""Local stand-in for Windows: the package must import with POSIX-only APIs gone."""

from __future__ import annotations

import subprocess
import sys
import textwrap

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
