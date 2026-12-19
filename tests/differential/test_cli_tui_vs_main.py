"""The terminal UI (bare `hermes`) against main's interactive REPL, differential on what a person's keystrokes do:
the same scenario through main and through new code, each in a pseudo-terminal with `tests/e2e/fake_provider.py`
as the model, comparing what reached the model (the user messages of every request, the tool results, the
conversation a resumed or interrupted turn carries), what was asked and kept (a secret written to `.env`, the
metrics answer written to config.yaml), and how the program ended (its status, main's resume line).

The screens are not compared: the two programs draw differently on purpose (the terminal UI replaces both of
main's terminal front ends). Each side waits for its own words where a scenario waits for something on screen
(`Step` values that are `{"main": ..., "new": ...}`); everything else is the same keystrokes.

These are the scenarios test_cli_repl_vs_main.py ran against the classic prompt (deleted with it; SPEC W3), moved
to the program a user now gets. Runs keep their directories under `$HERMES_TUI_RUNS/<name>/{main,new}` when set.
"""

import os
import re
import shutil
from pathlib import Path

import pytest
from main_tree import requires_main
from tests.differential.pty_pair import (
    NEEDS_UI,
    Scenario,
    Side,
    Step,
    cleaner,
    drive,
    prepare_home,
    run_plain,
    stop_daemons,
)
from tests.e2e import fake_provider

pytestmark = [requires_main, pytest.mark.platforms("linux"), NEEDS_UI]


def per_side(main: str, new: str) -> dict[str, str]:
    return {"main": main, "new": new}


TURN = (("ready", None), ("type", "hello"), ("keys", ("enter",)), ("wait", "Hello there, friend."),
        ("requests", 1), ("idle", 800))
SLOW_TOOL = {"delay": 2, "tool_calls": [{"name": "terminal", "arguments": {"command": "sleep 2; echo slow-done"}}]}
BUSY_SCRIPT = (SLOW_TOOL, {"text": "Finished first."}, {"text": "Answered second."})
LONG_REPLY = "\n".join(f"streamed line {n}" for n in range(1, 61))
PASTE3 = "alpha line\nbeta line\ngamma line"
PASTE8 = "\n".join(f"pasted row {n}" for n in range(1, 9))
CLARIFY = {"tool_calls": [{"name": "clarify", "arguments": {"questions": [
    {"question": "Which color should the logo be?", "choices": ["Teal", "Amber", "Plum"]}]}}]}
SKILL = ("skills/demo-keyed/SKILL.md", "---\nname: demo-keyed\ndescription: A demo skill that needs an API key.\n"
         "required_environment_variables:\n  - name: DEMO_API_KEY\n    prompt: Enter your Demo API key\n"
         "    help: Get one at https://example.com/keys\n---\n\n# Demo\n\nCall the demo API.\n")


def busy(last_reply: str) -> tuple[Step, ...]:
    """Send a turn whose tool call is slow, type a second message while it runs, wait for `last_reply`."""
    return (("ready", None), ("type", "first"), ("keys", ("enter",)), ("requests", 1), ("wait", "sleep 2"),
            ("type", "second"), ("keys", ("enter",)), ("wait", last_reply), ("idle", 1500), ("sent", None))


def asked(text: str, opened: dict[str, str], answer: tuple[Step, ...], reply: str) -> tuple[Step, ...]:
    """Send *text*, wait for the prompt (*opened*, each side's words), answer, wait for *reply*."""
    return (("ready", None), ("type", text), ("keys", ("enter",)), ("wait", opened), *answer,
            ("wait", reply), ("idle", 800), ("sent", None), ("results", None))


SCENARIOS: dict[str, Scenario] = {
    "text-turn": Scenario((*TURN, ("keys", ("up",)), ("idle", 500), ("draft", "hello"), ("sent", None))),
    "tool-call": Scenario(
        (("ready", None), ("type", "run echo"), ("keys", ("enter",)), ("wait", "Ran it."), ("idle", 800),
         ("sent", None), ("results", None)),
        script=({"tool_calls": [{"name": "terminal", "arguments": {"command": "echo hi-from-tool"}}]},
                {"text": "Ran it."})),
    "parallel-tools": Scenario(
        (("ready", None), ("type", "run two"), ("keys", ("enter",)), ("wait", "Ran both."), ("idle", 800),
         ("sent", None), ("results", None)),
        script=({"tool_calls": [{"name": "terminal", "arguments": {"command": "echo first-call"}},
                                {"name": "read_file", "arguments": {"path": "notes.txt"}}]},
                {"text": "Ran both."})),
    "multiline-alt-enter": Scenario(
        (("ready", None), ("type", "line one"), ("keys", ("alt-enter",)), ("type", "line two"),
         ("keys", ("alt-enter",)), ("type", "line three"), ("idle", 500), ("keys", ("enter",)),
         ("wait", "Hello there, friend."), ("idle", 800), ("sent", None))),
    "paste-3-lines": Scenario(
        (("ready", None), ("paste", PASTE3), ("type", " typed after"), ("idle", 500), ("keys", ("enter",)),
         ("wait", "Hello there, friend."), ("idle", 800), ("sent", None))),
    "paste-8-lines": Scenario(
        (("ready", None), ("paste", PASTE8), ("type", " typed after"), ("idle", 500), ("keys", ("enter",)),
         ("wait", "Hello there, friend."), ("idle", 800), ("sent", None))),
    # Ctrl+C mid-stream: the reply stops, no second request is made, and the next message carries the turn.
    "ctrl-c-streaming": Scenario(
        (("ready", None), ("type", "talk slowly"), ("keys", ("enter",)), ("wait", "streamed line 3"),
         ("keys", ("ctrl-c",)), ("idle", 1500), ("count", 1),
         ("type", "are you there?"), ("keys", ("enter",)), ("wait", "Still here."), ("idle", 800), ("sent", None)),
        script=({"text": LONG_REPLY, "chunk_delay": 0.6}, {"text": "Still here."})),
    "busy-interrupt": Scenario(busy("Finished first."), script=(SLOW_TOOL, {"delay": 3, "text": "Finished first."}),
                               config="display:\n  busy_input_mode: interrupt\n"),
    "busy-queue": Scenario(busy("Answered second."), script=BUSY_SCRIPT, config="display:\n  busy_input_mode: queue\n"),
    "busy-steer": Scenario(busy("Finished first."), script=BUSY_SCRIPT, config="display:\n  busy_input_mode: steer\n"),
    "clarify": Scenario(asked("design a logo", per_side("Other (type your answer)", "Which color should the logo be?"),
                              (("keys", ("down", "enter")),), "Amber it is."),
                        script=(CLARIFY, {"text": "Amber it is."})),
    "approval": Scenario(asked("clean up", per_side("Dangerous Command", "waiting for your answer"),
                               (("keys", ("enter",)),), "Removed it."),
                         script=({"tool_calls": [{"name": "terminal", "arguments": {"command": "rm -rf scratch-dir"}}]},
                                 {"text": "Removed it."})),
    "secret": Scenario(asked("load the demo skill", per_side("Skill Setup Required", "Enter your Demo API key"),
                             (("type", "abc123"), ("keys", ("enter",))), "Key saved."),
                       script=({"tool_calls": [{"name": "skill_view", "arguments": {"name": "demo-keyed"}}]},
                               {"text": "Key saved."}), files=(SKILL,)),
    # A clarify stopped with Ctrl+C: the next message's request carries the stopped call and its marker.
    "clarify-interrupted": Scenario(
        (("ready", None), ("type", "design a logo"), ("keys", ("enter",)),
         ("wait", per_side("Other (type your answer)", "Which color should the logo be?")),
         ("keys", ("ctrl-c",)), ("idle", 1500), ("type", "are you there?"), ("keys", ("enter",)),
         ("wait", "Amber it is."), ("idle", 800), ("sent", None), ("replay", None)),
        script=(CLARIFY, {"text": "Amber it is."})),
    "resume": Scenario((("ready", None), ("type", "and now?"), ("keys", ("enter",)), ("wait", "Hello there, friend."),
                        ("idle", 800), ("sent", None)),
                       script=({"text": "Noted: kiwi."}, {"text": "Hello there, friend."}),
                       prepare=("remember the word kiwi",), argv=("--resume", "$PRIOR")),
    "continue": Scenario((("ready", None), ("type", "and now?"), ("keys", ("enter",)),
                          ("wait", "Hello there, friend."), ("idle", 800), ("sent", None)),
                         script=({"text": "Noted: kiwi."}, {"text": "Hello there, friend."}),
                         prepare=("remember the word kiwi",), argv=("--continue",)),
    "exit-command": Scenario((*TURN, ("type", "/exit"), ("keys", ("enter",)), ("exit", None))),
    "ctrl-d-exit": Scenario((*TURN, ("keys", ("ctrl-d",)), ("exit", None))),
    # The shared-metrics question on an undecided profile, answered "No thanks": the same answer is kept.
    "first-run-consent": Scenario((("wait", "No thanks"), ("idle", 800), ("keys", ("enter",)), ("ready", None),
                                   ("consent", None)), answered=False),
}


def run_side(main: bool, name: str, scenario: Scenario, root: Path) -> str:
    run = root / name / ("main" if main else "new")
    run.mkdir(parents=True)
    server = fake_provider.serve([dict(s) for s in scenario.script], run / "requests.jsonl")
    side = Side(main, run, port=server.server_address[1])
    clean = cleaner(run)
    try:
        prepare_home(side, scenario)
        args = list(scenario.argv)
        for prompt in scenario.prepare:
            _, said, status = run_plain(side, ["chat", "-q", prompt, "-Q"], str)
            found = re.search(r"session_id: (\S+)", said)
            side.frames.append(f"=== prepared with chat -q {prompt!r} -Q (status {status}, "
                               f"{'a session id' if found else 'no session id'})")
            args = [found.group(1) if found and a == "$PRIOR" else a for a in args]
        drive(side, scenario.steps, args, clean)
    finally:
        server.shutdown()
        server.server_close()
        stop_daemons(run)
    text = "\n".join(side.frames) + "\n"
    (run / "frames.txt").write_text(text)  # what was compared, beside the run, for a person to read
    return text


# Behaviour main has that the backend has not built yet, by scenario: each names its owner and flips to a failure
# (strict) the day it is built, so the entry is removed with the fix.
NOT_BUILT = {
}


@pytest.mark.parametrize("name", [
    pytest.param(name, marks=pytest.mark.xfail(strict=True, reason=NOT_BUILT[name])) if name in NOT_BUILT else name
    for name in SCENARIOS])
def test_the_terminal_ui_does_what_mains_repl_does(name: str, tmp_path: Path) -> None:
    root = Path(os.environ["HERMES_TUI_RUNS"]) if os.environ.get("HERMES_TUI_RUNS") else tmp_path
    if (root / name).exists():
        stop_daemons(root / name)
        shutil.rmtree(root / name)
    scenario = SCENARIOS[name]
    theirs = run_side(True, name, scenario, root)
    ours = run_side(False, name, scenario, root)
    if name == "secret":
        for side in ("main", "new"):
            run = root / name / side
            assert b"abc123" not in (run / "requests.jsonl").read_bytes()
            assert "DEMO_API_KEY=abc123" in (run / "home" / ".env").read_text()
    assert ours == theirs, f"{name}: main and the terminal UI differ (runs under {root / name})"
