"""`hermes pm` commands and their arguments (`pm`).

`main`: its argparse tree, captured from `pm.cli.main` in `main`'s Python (`probes/main_pm.py`). The rewrite:
`pm.cli.build_parser()`, walked by the same function, with each command placed at its handler in
`pm.cli.COMMANDS`. Ids: `pm install`, `pm install --extra`, positionals as `pm install <names>`.
Proofs: `tests/differential/test_pm_cli.py::test_every_help_page_is_main_s` compares the help page (the
commands and every argument with its help) of each command its `COMMANDS` list names.
"""

import argparse
import ast
import functools
import importlib
import inspect
import sys
from collections.abc import Sequence
from pathlib import Path

from rows import Proofs, Row, Surface, run_in_main

SURFACE = "pm"
_PROBES = Path(__file__).resolve().parents[1] / "probes"
_HELP_TEST = "tests/differential/test_pm_cli.py"


@functools.cache
def _main(main: Path) -> tuple[Row, ...]:
    data = run_in_main(main, _PROBES / "main_pm.py", Path("/home/dev/workspaces/_refs/tmp/parity/main-probe-pm"))
    assert isinstance(data, list)
    return tuple(Row(SURFACE, r["id"], r["label"], r["where"]) for r in data)


def main_rows(main: Path) -> list[Row]:
    return list(_main(main))


def rewrite_rows(repo: Path) -> list[Row]:
    sys.path.insert(0, str(_PROBES))
    try:
        from main_pm import walk
    finally:
        sys.path.remove(str(_PROBES))
    from pm.cli import COMMANDS, build_parser

    def where_of(command: str, parser: argparse.ArgumentParser) -> str:
        handler = COMMANDS.get(command)
        cells = dict(zip(handler.__code__.co_freevars, handler.__closure__ or (), strict=True)) if handler else {}
        if "module" not in cells:
            return "src/pm/cli.py"
        target = getattr(importlib.import_module(cells["module"].cell_contents), cells["name"].cell_contents)
        path = Path(inspect.getfile(target)).resolve().relative_to(repo.resolve())
        return f"{path.as_posix()}:{inspect.getsourcelines(target)[1]}"

    return [Row(SURFACE, r["id"], r["label"], r["where"]) for r in walk(build_parser()[0], where_of)]


def proofs(repo: Path, rows: Sequence[Row]) -> Proofs:
    test = repo / _HELP_TEST
    if not test.is_file():
        return Proofs()
    tree = ast.parse(test.read_text(encoding="utf-8"))
    commands = next(
        (ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
         and any(isinstance(t, ast.Name) and t.id == "COMMANDS" for t in node.targets)),
        [],
    )
    tested = {" ".join(("pm", c)).strip() for c in commands}
    proof = (f"{_HELP_TEST}::test_every_help_page_is_main_s",)
    return Proofs({row.id: proof for row in rows if " ".join(row.id.split()[:2]) in tested})


SURFACES = (Surface(SURFACE, "pm", main_rows, rewrite_rows, proofs),)
