"""Comparison test files and what their module docstrings say they compare.

A comparison test is one that runs `main` (or reads what `main` produced) beside the rewrite:
`tests/differential/*`, compat's real-home shapes (`tests/integration/test_compat_*`), and the integration
tests that compare with `main`'s captured fixtures (`contracts/fixtures`). Its module docstring's first
paragraph names what it compares in backticks (`hermes config show`, `/status`) or as plain tool names;
that sentence is the mechanical link from a feature to its test.
"""

import ast
import functools
import re
from pathlib import Path

GLOBS = ("tests/differential/test_*.py", "tests/integration/test_compat_*.py")


@functools.cache
def comparison_files(repo: Path) -> tuple[Path, ...]:
    return tuple(sorted({p for glob in GLOBS for p in repo.glob(glob)}))


@functools.cache
def summary(path: Path) -> str:
    """The first paragraph of the module docstring."""
    doc = ast.get_docstring(ast.parse(path.read_text(encoding="utf-8", errors="replace"))) or ""
    return doc.split("\n\n")[0]


def backticked(text: str) -> list[str]:
    return re.findall(r"`([^`]+)`", text)


def mentioned(repo: Path, names: set[str], *, prefix: str = "") -> dict[str, tuple[str, ...]]:
    """name -> comparison files (whole-file ids) whose summary names it as a word; `prefix` limits the files."""
    out: dict[str, list[str]] = {}
    for path in comparison_files(repo):
        if prefix and not path.name.startswith(prefix):
            continue
        text = summary(path)
        for name in names:
            if re.search(rf"(?<![\w/-]){re.escape(name)}(?![\w-])", text):
                out.setdefault(name, []).append(path.relative_to(repo).as_posix())
    return {k: tuple(v) for k, v in out.items()}
