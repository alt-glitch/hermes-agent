"""`hermes pm` against main: help pages, flag errors, the host target, and the lock as each reads it."""

from __future__ import annotations

import contextlib
import io
import os

import pytest
from baseline import requires_baseline, run_baseline

from pm import Target
from pm.layout import PACKAGE_DIR
from pm.artifacts.lockfile import Lock
from pm.artifacts.target import detect
from pm.cli import main

COMMANDS = ["", "lock", "install", "env", "doctor", "repair", "environment", "gc", "bundle", "status", "update"]
BASELINE_HELP = """
import contextlib, io, json, os, sys
os.environ["COLUMNS"] = "100"
from pm.cli import main
pages = {}
for command in json.load(sys.stdin):
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.suppress(SystemExit):
        main(([command] if command else []) + ["--help"])
    pages[command] = out.getvalue()
print(json.dumps(pages))
"""


def _ours(argv: list[str]) -> str:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.suppress(SystemExit):
        main(argv)
    return out.getvalue()


@requires_baseline
def test_every_help_page_is_main_s(monkeypatch: pytest.MonkeyPatch) -> None:
    theirs = run_baseline(BASELINE_HELP, COMMANDS)
    monkeypatch.setenv("COLUMNS", "100")
    for command in COMMANDS:
        assert _ours(([command] if command else []) + ["--help"]) == theirs[command], command


@requires_baseline
def test_the_host_target_and_every_lock_row_read_the_same() -> None:
    theirs = run_baseline("""
import json, sys
from pm.lock import Lockfile
from pm.store import ALL_TARGETS, current_target
lock = Lockfile("pm/lock.json")
rows = {f"{n}/{t}": [a.get("url") for a in lock.artifacts(n, t)] for n in lock.names() for t in ALL_TARGETS}
print(json.dumps({"target": current_target(), "rows": rows}))
""", None)
    assert detect().value == theirs["target"]
    ours = Lock.load(PACKAGE_DIR / "lock.json")
    for key, urls in theirs["rows"].items():
        name, target = key.split("/")
        found = ours[name].for_target(Target(target))
        assert [a.url for a in found or ()] == urls, key


@requires_baseline
@pytest.mark.parametrize("argv", [
    ["install", "--target", "bogus", "x"],
    ["install", "--target", "linux-x64"],
    ["install", "--tools-only", "--extra", "voice"],
    ["install", "--trust-recorded", "node"],
    ["install", "--test-environment", "--tools-only"],
])
def test_flag_errors_are_main_s(argv: list[str], tmp_path: pytest.TempPathFactory) -> None:
    theirs = run_baseline("""
import json, subprocess, sys
done = subprocess.run([sys.executable, "-m", "pm.cli", *json.load(sys.stdin)], capture_output=True, text=True)
print(json.dumps(done.stdout))
""", argv)
    os.environ.setdefault("HERMES_HOME", str(tmp_path))
    assert _ours(argv) == theirs
