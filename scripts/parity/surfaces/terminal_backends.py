"""Execution backends the terminal tool can run commands in (`terminal-backends`).

`main` (parsed, not imported: `terminal_backends.backends` pulls in the agent): the keys of `_ENV_BUILDERS` in
`terminal_backends/backends.py` (the built-in backend -> builder table; anything else goes to the plugin
registry), plus each `terminal_backend=` of a `LeftCoreFeature` in `hermes_cli/left_core_migration/rows.py`
(a backend that moved out of core into an installable plugin; `terminal.backend` still accepts it).
The rewrite: `hermes.tools.exec.policy.BACKENDS`. Ids are the `terminal.backend` values (`docker`,
`vercel_sandbox`); labels are the first line of the backend module's docstring.
Proofs: a `tests/differential/test_tools_exec*` file whose docstring names "the <id> backend".
"""

import ast
import importlib.util
import re
from collections.abc import Sequence
from pathlib import Path

from rows import Proofs, Row, Surface, where

SURFACE = "terminal-backends"


def _doc_line(path: Path) -> str:
    if not path.is_file():
        return ""
    doc = ast.get_docstring(ast.parse(path.read_text(encoding="utf-8"))) or ""
    return doc.splitlines()[0] if doc else ""


def _assigned_dict(tree: ast.Module, name: str) -> ast.Dict | None:
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
            return node.value if isinstance(node.value, ast.Dict) else None
    return None


def main_rows(main: Path) -> list[Row]:
    table = main / "terminal_backends/backends.py"
    builders = _assigned_dict(ast.parse(table.read_text(encoding="utf-8")), "_ENV_BUILDERS")
    assert builders is not None, "main's _ENV_BUILDERS is not a dict literal"
    rows: list[Row] = []
    for key in builders.keys:
        assert isinstance(key, ast.Constant) and isinstance(key.value, str)
        label = _doc_line(main / "terminal_backends" / f"{key.value}.py") or f"{key.value} backend"
        rows.append(Row(SURFACE, key.value, label, where(main, table, key.lineno)))
    left = main / "hermes_cli/left_core_migration/rows.py"
    for node in ast.walk(ast.parse(left.read_text(encoding="utf-8"))):
        if not isinstance(node, ast.Call):
            continue
        keywords = {k.arg: k.value for k in node.keywords if k.arg}
        backend, label = keywords.get("terminal_backend"), keywords.get("label")
        if isinstance(backend, ast.Constant) and isinstance(backend.value, str):
            text = label.value if isinstance(label, ast.Constant) else backend.value
            rows.append(Row(SURFACE, backend.value, f"{text} (left core: an installable plugin)",
                            where(main, left, node.lineno)))
    return rows


def rewrite_rows(repo: Path) -> list[Row]:
    from hermes.tools.exec.policy import BACKENDS

    rows: list[Row] = []
    for name, spec in BACKENDS.items():
        found = importlib.util.find_spec(spec.module)
        path = Path(found.origin) if found and found.origin else repo / "src/hermes/tools/exec/policy.py"
        rows.append(Row(SURFACE, name, _doc_line(path) or f"{name} backend", where(repo, path, 1)))
    return rows


def proofs(repo: Path, rows: Sequence[Row]) -> Proofs:
    by_id: dict[str, list[str]] = {}
    for test in sorted((repo / "tests/differential").glob("test_tools_exec*.py")):
        doc = ast.get_docstring(ast.parse(test.read_text(encoding="utf-8"))) or ""
        for row in rows:
            if re.search(rf"\bthe {re.escape(row.id)} backend\b", doc):
                by_id.setdefault(row.id, []).append(test.relative_to(repo).as_posix())
    return Proofs({k: tuple(v) for k, v in by_id.items()})


SURFACES = (Surface(SURFACE, "tools", main_rows, rewrite_rows, proofs),)
