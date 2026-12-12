"""Slash commands that report on the conversation (`/status`, `/config`, `/toolsets`, `/usage`,
`/context`, `/tools`) and the ones that rewind it (`/undo`, `/retry`), differential: the REPL
harness of `test_cli_repl_vs_main.py` (same pty, same fake provider, same normalizations), typed
after a turn, compared with main's screens.

Not covered beyond what the REPL harness leaves out: values that differ between the two installs on
purpose (the version label), and rate-limit headers (the fake provider sends none).
"""

import difflib
import os
import re
import shutil
from pathlib import Path

import pytest
from test_cli_repl_vs_main import BASE, NO_CONFIRM, TURN, Scenario, run_side, slash, stop_daemons
from test_cli_repl_vs_main import record as record

TWO_TURNS = (*TURN, ("type", "and again"), ("keys", ("enter",)), ("wait", "Second answer."), ("idle", 800))
SCRIPT = ({"text": "Hello there, friend."}, {"text": "Second answer."}, {"text": "Third answer."})

SCENARIOS: dict[str, Scenario] = {
    "slash-report": Scenario((*TURN, *slash("/status"), ("snap", "status"), *slash("/config"), ("snap", "config")),
                             script=SCRIPT),
    "slash-toolsets": Scenario((*TURN, *slash("/toolsets"), ("snap", "toolsets")), script=SCRIPT),
    "slash-platforms": Scenario((*TURN, *slash("/platforms list"), ("snap", "platforms"),
                                 *slash("/platforms pause telegram"), ("snap", "pause")), script=SCRIPT),
    "slash-usage": Scenario((*TURN, *slash("/usage"), ("snap", "usage")), script=SCRIPT),
    "slash-context": Scenario((*TURN, *slash("/context"), ("snap", "context")), script=SCRIPT),
    "slash-rewind": Scenario((*TWO_TURNS, *slash("/undo"), ("snap", "undo"), ("keys", ("ctrl-u",)),
                              *slash("/retry"), ("wait", "Third answer."), ("idle", 800), ("snap", "retry"),
                              ("sent", None)), script=SCRIPT, config=NO_CONFIRM, normalize=BASE),
}


# Not built yet: what each needs (plans/cli.md).
WAITING = {"slash-context": "agent: Session.context_breakdown prices the system prompt 22 and the conversation 20 "
                            "tokens below main's estimate, and lists no context files (main's `Context files` block: "
                            "SOUL.md ~167 tokens); the layout is main's (plans/agent.md 'From cli (run 4)')"}


# Lines whose row `main` does not fix, compared as present once each, not by position. `/retry` prints
# "Retrying" before it hands the message back (`cli_session_mixin.py` `retry_last`), but that print goes through
# prompt_toolkit's stdout proxy while the message's echo is printed by the chat thread, so on `main`'s screen it
# lands above or below the echo from run to run (both seen, 2026-12-11). The rewrite prints it first.
FLOATING = {"slash-rewind": re.compile(r'^\(\^_\^\)b Retrying: "hello"\n', re.M)}


def _settled(name: str, screen: str) -> tuple[str, int]:
    """*screen* without its floating lines, and how many there were."""
    pattern = FLOATING.get(name)
    return pattern.subn("", screen) if pattern else (screen, 0)


@pytest.mark.parametrize("name", [pytest.param(name, marks=pytest.mark.xfail(reason=WAITING[name], strict=True))
                                  if name in WAITING else name for name in SCENARIOS])
def test_slash_matches_main(name: str, record: Path, tmp_path: Path) -> None:
    root = Path(os.environ["HERMES_REPL_RUNS"]) if os.environ.get("HERMES_REPL_RUNS") else tmp_path
    scenario = SCENARIOS[name]
    stop_daemons(root / name)
    if (root / name).exists():
        shutil.rmtree(root / name)
    theirs = run_side(True, name, scenario, root, record)
    ours = run_side(False, name, scenario, root, record)
    if name == "slash-platforms":
        # The installed package has no top-level cli.py. Verify the exact old and new instructions
        # in both snapshots before comparing the rest of the report and the messaging-only notice.
        old, new = "\n    python cli.py --gateway\n", "\n    hermes gateway run\n"
        assert theirs.count(old) == ours.count(new) == 2
        theirs = theirs.replace(old, new)
    (theirs, floating_main), (ours, floating_new) = _settled(name, theirs), _settled(name, ours)
    assert floating_new == floating_main, f"{name}: {floating_main} floating line(s) in main, {floating_new} here"
    if ours != theirs:
        diff = "".join(difflib.unified_diff(theirs.splitlines(True), ours.splitlines(True), "main", "new", n=2))
        pytest.fail(f"{name}: the screens differ (main and new under {record})\n{diff[:8000]}")
