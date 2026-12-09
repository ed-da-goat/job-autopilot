"""Windows opens text files as cp1252 unless told otherwise, so product code must always say UTF-8.

ruff's PLW1514 (enabled in pyproject.toml) catches `open()` and typed `Path` calls; it cannot
type every `tmp.read_text()`. This AST scan covers the rest: any `.read_text(` / `.write_text(`
call in `jobhunt/` or `scripts/` without an `encoding=` keyword fails.
"""

from __future__ import annotations

import ast
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def test_product_code_names_an_encoding_for_every_text_read_and_write():
    missing = []
    for folder in ("jobhunt", "scripts"):
        for path in sorted((REPO / folder).rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr in ("read_text", "write_text")
                    and not any(kw.arg == "encoding" for kw in node.keywords)
                ):
                    missing.append(f"{path.relative_to(REPO).as_posix()}:{node.lineno}")
    assert missing == []
