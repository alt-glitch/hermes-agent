"""Slash commands that report on the conversation (`/status`, with its egress section, `/config`, `/toolsets`, `/usage`,
`/context`, `/tools`) and the ones that rewind it (`/undo`, `/retry`), differential: the REPL
harness of `test_cli_repl_vs_main.py` (same pty, same fake provider, same normalizations), typed
after a turn, compared with main's screens.

Not covered beyond what the REPL harness leaves out: values that differ between the two installs on
purpose (the version label), and rate-limit headers (the fake provider sends none).
"""

import difflib
import json
import os
import re
import shutil
from pathlib import Path

import pytest
from main_tree import requires_main
from test_cli_repl_vs_main import BASE, NO_CONFIRM, TURN, Scenario, Side, run_side, slash, stop_daemons
from test_cli_repl_vs_main import record as record

TWO_TURNS = (*TURN, ("type", "and again"), ("keys", ("enter",)), ("wait", "Second answer."), ("idle", 800))
SCRIPT = ({"text": "Hello there, friend."}, {"text": "Second answer."}, {"text": "Third answer."})

SCENARIOS: dict[str, Scenario] = {
    "slash-autoprune": Scenario((("ready", None), *slash("/autoprune later"), ("snap", "remind"),
                                *slash("/autoprune on"), ("snap", "enabled"),
                                *slash("/autoprune off"), ("snap", "disabled"))),
    "slash-report": Scenario((*TURN, *slash("/status"), ("snap", "status"), *slash("/config"), ("snap", "config")),
                             script=SCRIPT),
    # `/status` on a profile with the egress firewall enabled but never set up: the egress section follows.
    "slash-status-egress": Scenario((*TURN, *slash("/status"), ("snap", "status")), script=SCRIPT,
                                    config="proxy:\n  enabled: true\n"),
    "slash-toolsets": Scenario((*TURN, *slash("/toolsets"), ("snap", "toolsets")), script=SCRIPT),
    "slash-platforms": Scenario((*TURN, *slash("/platforms list"), ("snap", "platforms"),
                                 *slash("/platforms pause telegram"), ("snap", "pause")), script=SCRIPT),
    "slash-usage": Scenario((*TURN, *slash("/usage"), ("snap", "usage")), script=SCRIPT),
    "slash-context": Scenario((*TURN, *slash("/context"), ("snap", "context")), script=SCRIPT),
    # Fast synthetic turns can cross the 2 s accounting threshold on just one side under load.
    # Require every footer, including the first one before the second prompt.
    "slash-rewind": Scenario((*TWO_TURNS, *slash("/undo"), ("snap", "undo"), ("keys", ("ctrl-u",)),
                              *slash("/retry"), ("wait", "Third answer."), ("idle", 800), ("snap", "retry"),
                              ("sent", None)), script=tuple(dict(step, delay=2.2) for step in SCRIPT),
                             config=NO_CONFIRM, normalize=(*BASE, "require-footer")),
}


WAITING = {"slash-context": "main counts gateway persistence metadata in conversation history and sends different "
                            "system instructions. Keep the exact screen comparison until both inputs are reconciled."}


# Lines whose row `main` does not fix, compared as present once each, not by position. `/retry` prints
# "Retrying" before it hands the message back (`cli_session_mixin.py` `retry_last`), but that print goes through
# prompt_toolkit's stdout proxy while the message's echo is printed by the chat thread, so on `main`'s screen it
# lands above or below the echo from run to run (both seen, 2026-12-11). The rewrite prints it first.
FLOATING = {"slash-rewind": re.compile(r'^\(\^_\^\)b Retrying: "hello"\n', re.M)}


def _settled(name: str, screen: str) -> tuple[str, int]:
    """*screen* without its floating lines, and how many there were."""
    pattern = FLOATING.get(name)
    return pattern.subn("", screen) if pattern else (screen, 0)


def test_toolless_reply_timing_boundary() -> None:
    from hermes.cli.repl.display.toolrows import Tally

    turn = Tally()
    assert turn.summary(0) == turn.summary(1.999) == ""
    assert turn.summary(2) == "2.0s"
    turn.record("read_file", failed=False)
    assert turn.summary(0.1) == "0.1s · read 1 file"


@requires_main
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
    if name == "slash-rewind":
        footer = "\n" + "─" * 40 + "\n\n─ $T · $TIME\n"
        for screen in (theirs, ours):
            undo, retry = screen.split("=== retry\n")
            assert undo.count(footer) == 2 and retry.count(footer) == 3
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


@requires_main
def test_context_all_prices_the_actual_request_and_local_files(record: Path, tmp_path: Path) -> None:
    """The original gateway ignores 'all'. Check costs against the request the scripted provider received."""
    case = Scenario((*TURN, *slash("/context all"), ("snap", "expanded")), script=SCRIPT)
    screen = run_side(False, "context-all", case, tmp_path, record)
    run = tmp_path / "context-all" / "new"
    request, = Side(main=False, run=run).requests()
    schemas = {tool["function"]["name"]: json.dumps(tool, ensure_ascii=False).encode() for tool in request["tools"]}
    file_bytes = sum(len(schemas[name]) for name in ("read_file", "search_files", "write_file", "patch"))
    assert f"{'file':<24}   4 tools ~{(file_bytes + 3) // 4:>8,} tokens" in screen
    index = request["messages"][0]["content"].splitlines()
    skill_line, = [line for line in index if line.lstrip().startswith("- claude-code:")]
    skill = run / "home" / "skills" / "autonomous-ai-agents" / "claude-code" / "SKILL.md"
    assert (f"{'claude-code':<28} index ~{(len(skill_line.encode()) + 3) // 4:>6,}  "
            f"SKILL.md ~{(len(skill.read_bytes()) + 3) // 4:>8,} tokens") in screen
    assert screen.count("SKILL.md ~") == 15
    soul = (run / "home" / "SOUL.md").read_bytes().strip()
    assert f"Context files\n  ✓ SOUL.md ~{(len(soul) + 3) // 4:>9,} tokens" in screen
    assert "Use /context all" not in screen
