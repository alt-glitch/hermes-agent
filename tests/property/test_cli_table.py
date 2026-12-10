"""The command table is the source of truth for help and completion (HELP-GOLDEN, COMPLETION-PURE).

HELP-GOLDEN: every command path in the table renders, through argparse built for that path only,
the help page captured from the old code (`contracts/cli/`), byte for byte after the capture
harness's normalisation, and building it imports no other command's table module.

COMPLETION-PURE: the completion scripts are a function of the table alone: whatever the account
home, the Hermes home or the terminal width, each script equals the one captured from the old code.
"""

from __future__ import annotations

import contextlib
import io
import os
import re
import sys
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from hermes_agent.cli import completion, parser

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
    return (GOLDEN / "cli" / ("hermes" + "".join(f" {p}" for p in path) + ".txt").replace(" ", "__")).read_text()


@pytest.mark.parametrize("path", PATHS, ids=lambda p: " ".join(p) or "hermes")
def test_every_row_renders_its_golden_help_page(path, monkeypatch):
    monkeypatch.setenv("COLUMNS", "100")
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setenv("TERM", "dumb")
    for name in [m for m in sys.modules if m.startswith("hermes_agent.cli.table.")]:
        monkeypatch.delitem(sys.modules, name)
    out = io.StringIO()
    with contextlib.redirect_stdout(out), pytest.raises(parser.Finished) as done:
        parser.parse([*path, "--help"], lambda: {"home": CAPTURE_HOME, "home_path": CAPTURE_HOME})
    assert done.value.status == 0
    assert normalize(out.getvalue()) == golden_page(path)
    loaded = {m.rsplit(".", 1)[1] for m in sys.modules if m.startswith("hermes_agent.cli.table.")}
    assert loaded <= ({parser.top_rows()[path[0]].module} if path else set())


def golden_output(name: str) -> str:
    return (GOLDEN / "outputs" / f"{name}.txt").read_text().split("\n", 2)[2]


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
