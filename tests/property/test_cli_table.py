"""The command table is the source of truth for help, completion and dispatch.

HELP-GOLDEN: every command path in the table renders, through argparse built for that path only,
the help page captured from `main` (`contracts/cli/`), byte for byte after the capture harness's
normalisation, and building it imports no other command's table module.

COMPLETION-PURE: the completion scripts are a function of the table alone: whatever the account
home, the Hermes home or the terminal width, each script equals the one captured from `main`.

TABLE-CLOSED: every handler and value parser a row names exists; the table holds every one of
the 444 paths `main`'s help pages list.
"""

import contextlib
import importlib
import io
import os
import re
import sys
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from hermes.cli import completion, parser, table
from hermes.cli.spec import Type

REPO = Path(__file__).resolve().parents[2]
GOLDEN = REPO / "contracts"
# The capture harness ran with this width and a home path of this exact length (help text wraps).
CAPTURE_HOME = "/tmp/hermes-contract/hAAAAAAAA/home"
VERSION = re.compile(r"v?git\.[0-9a-f]{7,}|\b[0-9a-f]{8}\b(?= *$)|\(\d{4}\.\d+\.\d+\)")
PATHS = [tuple(line.split()[1:]) for line in (GOLDEN / "cli" / "INDEX").read_text().splitlines()]


def normalize(text: str) -> str:
    text = VERSION.sub("$VERSION", text.replace(CAPTURE_HOME, "$HERMES_HOME"))
    return "\n".join(line.rstrip() for line in text.splitlines()) + "\n"


def golden_page(path: tuple[str, ...]) -> str:
    """`main`'s help page, or its intended copy (a difference with a row in `contracts/intended/REASONS.md`)."""
    name = ("hermes" + "".join(f" {p}" for p in path) + ".txt").replace(" ", "__")
    intended = GOLDEN / "intended" / "cli" / name
    return (intended if intended.is_file() else GOLDEN / "cli" / name).read_text()


@pytest.mark.parametrize("path", PATHS, ids=lambda p: " ".join(p) or "hermes")
def test_every_row_renders_its_golden_help_page(path, monkeypatch):
    monkeypatch.setenv("COLUMNS", "100")
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setenv("TERM", "dumb")
    for name in [m for m in sys.modules if m.startswith("hermes.cli.table.")]:
        monkeypatch.delitem(sys.modules, name)
    out = io.StringIO()
    with contextlib.redirect_stdout(out), pytest.raises(SystemExit) as done:
        parser.parse([*path, "--help"], lambda: {"home": CAPTURE_HOME, "home_path": CAPTURE_HOME})
    assert done.value.code == 0
    assert normalize(out.getvalue()) == golden_page(path)
    loaded = {m.rsplit(".", 1)[1] for m in sys.modules if m.startswith("hermes.cli.table.")}
    assert loaded <= ({parser.top_rows()[path[0]].module} if path else set())


def golden_output(name: str) -> str:
    """`main`'s captured output, or its intended copy (a difference with a row in `contracts/intended/REASONS.md`)."""
    intended = GOLDEN / "intended" / "outputs" / f"{name}.txt"
    return (intended if intended.is_file() else GOLDEN / "outputs" / f"{name}.txt").read_text().split("\n", 2)[2]


homes = st.sampled_from(["/root/.hermes", "/home/u/.hermes/profiles/work", "/tmp/x y/home", "~/h", "C:\\h", ""])


@given(homes, homes, st.integers(20, 300), st.sampled_from(["bash", "zsh", "fish"]))
@settings(max_examples=60, deadline=None)
def test_completion_is_a_function_of_the_table_alone(account, home, columns, shell):
    saved = dict(os.environ)
    os.environ.update(HOME=account, HERMES_HOME=home, COLUMNS=str(columns))
    try:
        text = completion.renderer(lambda: {"home": home, "home_path": home})
        script = completion.SHELLS[shell](completion.commands(text)) + "\n"
    finally:
        os.environ.clear()
        os.environ.update(saved)
    assert script == golden_output(f"completion-{shell}")


def all_specs():
    yield table.ROOT
    for row in table.COMMANDS:
        yield from parser.module_nodes(row.module).values()


def test_every_named_handler_and_value_parser_exists():
    """TABLE-CLOSED."""
    targets = []
    for spec in all_specs():
        targets += [t for t in (spec.handler, *spec.flags.values()) if t]
        targets += [v.target for a in spec.arguments for v in a.options.values() if isinstance(v, Type)]
    for target in targets:
        module, _, name = target.partition(":")
        assert callable(getattr(importlib.import_module(module), name)), target


def test_the_table_holds_every_path_main_lists():
    """TABLE-CLOSED. The table also holds paths `main`'s help pages do not list (`login`), which the
    capture's crawl cannot reach."""
    assert set(PATHS) <= {spec.path for spec in all_specs()}
