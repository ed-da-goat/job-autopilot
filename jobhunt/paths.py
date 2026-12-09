"""Where job-hunt keeps its files.

home()      the folder holding the user's files (data/, PROFILE.md, .env, resume/).
data_dir()  home()/data.
resource()  a read-only file that ships with the tool (templates, examples, seed list).

In a source checkout, home() is the checkout root, so nothing changes for developers. When the
package is installed as a program, home() is $JOBHUNT_HOME or ~/JobAutopilot, and shipped files
live in the package's _bundled/ folder.
"""

from __future__ import annotations

import os
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
BUNDLED_DIR = PACKAGE_DIR / "_bundled"


def checkout_root() -> Path | None:
    """The source checkout root if this package sits in one, else None."""
    root = PACKAGE_DIR.parent
    if (root / "pyproject.toml").is_file() and (root / "data").is_dir():
        return root
    return None


def home() -> Path:
    env = os.environ.get("JOBHUNT_HOME")
    if env:
        path = Path(env).expanduser()
    else:
        path = checkout_root() or Path.home() / "JobAutopilot"
    path.mkdir(parents=True, exist_ok=True)
    return path


def data_dir() -> Path:
    path = home() / "data"
    path.mkdir(parents=True, exist_ok=True)
    return path


def resource(rel: str | Path) -> Path:
    """Path to a file shipped with the tool, given its repo-relative path (e.g. data/x.toml)."""
    root = checkout_root()
    return (root if root is not None else BUNDLED_DIR) / rel
