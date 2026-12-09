"""Cross-process mutex for apply sessions.

`applysession.py`'s `_PROC` global only prevents two starts within the same
process — it cannot stop a UI-launched session from racing a manual CLI run
(both spawn Chrome against the same profile). `held()` takes an exclusive
file lock on `data/apply.lock` so at most one apply session — CLI or
UI-launched — runs at a time, across processes.

The lock (the `filelock` package: flock on POSIX, msvcrt on Windows) is held on
the process's open file handle and released by the OS when it closes, including
on a hard kill or crash.
There is no lockfile-staleness case to handle here.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from filelock import FileLock, Timeout

DEFAULT_LOCK_PATH = Path("data/apply.lock")


class ApplySessionActiveError(RuntimeError):
    """Raised when another process already holds the apply-session lock."""


@contextmanager
def held(lock_path: Path = DEFAULT_LOCK_PATH) -> Iterator[None]:
    """Hold an exclusive, non-blocking lock on `lock_path` for the block.

    Raises ApplySessionActiveError immediately if another process holds it.
    """
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock = FileLock(str(lock_path), timeout=0)
    try:
        lock.acquire()
    except Timeout as exc:
        raise ApplySessionActiveError("another apply session is already running — one at a time") from exc
    try:
        yield
    finally:
        lock.release()  # the OS also drops it if this process is killed
