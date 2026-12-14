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

import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from main_tree import environment, hermes, launcher, requires_main
from tests.differential.intended import as_intended
from tests.differential.pty_pair import (
    ANSWERED,
    COLUMNS,
    KEY_GAP,
    LINES,
    model_requests,
    own_store,
    stop_daemons,
    user_texts,
)
from tests.e2e import fake_provider
from tests.e2e.repl_pty import Terminal, Timeout

REPO = Path(__file__).resolve().parents[2]
NEW = Path(sys.executable).parent / "hermes"
BUNDLE = REPO / "apps" / "tui" / "dist" / "hermes-terminal.js"
pytestmark = [requires_main, pytest.mark.platforms("linux"),
              pytest.mark.skipif(not BUNDLE.is_file() or shutil.which("node") is None,
                                 reason="the terminal UI is built by `just tui build` and runs on node")]

PROMPT = "\u276f"  # both composers' glyph
READY = {"main": PROMPT, "new": "\u25cf "}  # main's prompt; the terminal UI's status dot (its backend answered)

Step = tuple[str, Any]


@dataclass(frozen=True)
class Scenario:
    steps: tuple[Step, ...]
    script: tuple[dict, ...] = ({"text": "Hello there, friend."},)
    config: str = ""
    answered: bool = True
    argv: tuple[str, ...] = ()
    prepare: tuple[str, ...] = ()  # a `chat -q` turn run first in the same home; its session id is $PRIOR
    files: tuple[tuple[str, str], ...] = ()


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


@dataclass
class Side:
    """One program under test, in one run directory."""

    main: bool
    run: Path
    port: int = 0
    frames: list[str] = field(default_factory=list)

    @property
    def name(self) -> str:
        return "main" if self.main else "new"

    def command(self, args: list[str]) -> tuple[list[str], dict[str, str]]:
        env = {"HOME": str(self.run / "u"), "HERMES_HOME": str(self.run / "home"), "LANG": "C.UTF-8",
               "LC_ALL": "C.UTF-8", "TZ": "UTC", "TERM": "xterm-256color", "HERMES_NO_UPDATE_CHECK": "1",
               "XDG_CACHE_HOME": str(self.run / "cache"), "XDG_CONFIG_HOME": str(self.run / "u" / ".config")}
        base = environment()
        # Each side on a store of its own: this build converts a store it runs on (pm take-over), so pointing it
        # at main's shared store (baseline.env) removed main's facts.json under every other run on the host.
        runtime = own_store(self.run, Path(base["HERMES_RUNTIME_DIR"]))
        if self.main:
            env.update(PATH="/usr/bin:/bin", BENCH_HOME=env["HERMES_HOME"], BENCH_CWD=str(self.run / "work"))
            return [str(launcher()), "/usr/bin/env", f"HERMES_RUNTIME_DIR={runtime}", str(hermes()), *args], env
        env.update(PATH=base["PATH"], HERMES_RUNTIME_DIR=str(runtime),
                   PLAYWRIGHT_BROWSERS_PATH=base["PLAYWRIGHT_BROWSERS_PATH"])
        return [str(NEW), *args], env  # bare `hermes` on a terminal: the terminal UI

    def requests(self) -> list[dict]:
        return model_requests(self.run)


def prepare_home(side: Side, scenario: Scenario) -> None:
    for name in ("home", "work", "u", "cache"):
        (side.run / name).mkdir(parents=True, exist_ok=True)
    (side.run / "home" / "config.yaml").write_text(
        f"model:\n  provider: custom\n  default: fake-model\n  base_url: http://127.0.0.1:{side.port}/v1\n"
        + (ANSWERED if scenario.answered else "") + scenario.config)
    (side.run / "home" / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
    (side.run / "work" / "notes.txt").write_text("a note for read_file\n")
    for relative, text in scenario.files:
        (side.run / "home" / relative).parent.mkdir(parents=True, exist_ok=True)
        (side.run / "home" / relative).write_text(text)


def cleaner(run: Path) -> Callable[[str], str]:
    """Run paths and session ids out of a frame (they differ between the runs, not between the programs)."""
    subs = [(re.compile(re.escape(str(run / "home"))), "$HERMES_HOME"),
            (re.compile(re.escape(str(run / "work"))), "$WORK"), (re.compile(re.escape(str(run))), "$RUN"),
            (re.compile(r"\b\d{8}_\d{6}_[0-9a-f]{6}\b"), "$SESSION"),
            (re.compile(r"\blocal-[0-9a-f]{16,64}\b"), "$SESSION")]

    def apply(text: str) -> str:
        for pattern, replacement in subs:
            text = pattern.sub(replacement, text)
        return text

    return apply


def act(term: Terminal, side: Side, verb: str, arg: Any, clean: Callable[[str], str]) -> None:
    said = arg[side.name] if isinstance(arg, dict) else arg
    if verb == "ready":
        term.wait_text(READY[side.name], timeout=150, screen_only=True)
        term.wait_idle(800, timeout=60)
    elif verb == "type":  # paced past main's paste-burst window (50 ms): what follows a key counts as typed
        term.type(str(said), per_key=0.01, lead=KEY_GAP)
    elif verb == "keys":
        term.press(*said, gap=KEY_GAP, lead=True)
    elif verb == "paste":
        term.paste(str(said))
    elif verb == "wait":
        term.wait_text(str(said), timeout=90)
    elif verb == "idle":
        term.wait_idle(int(said), timeout=90)
    elif verb == "requests":
        term.wait_for(lambda _: len(side.requests()) >= int(said), timeout=90, what=f"{said} model request(s)")
    elif verb == "count":
        side.frames.append(f"=== model requests so far: {len(side.requests())}")
    elif verb == "draft":  # the composer holds this text (history recall)
        term.wait_for(lambda t: any(re.search(rf"{PROMPT} {re.escape(str(said))}\s*$", row)
                                    for row in t.screen_lines()), timeout=10, what=f"the draft {said!r}")
        side.frames.append(f"=== draft: {said}")
    elif verb == "exit":
        code = term.wait_exit(60)
        # main's REPL says `hermes --resume ID`; the terminal UI says main's TUI words, `hermes --tui --resume ID`
        # (bare `hermes` is the terminal UI here, so both open it).
        shown = clean(bytes(term.raw).decode("utf-8", "replace").replace("\r\n", "\n"))
        resumes = {f"hermes --resume {sid}" for sid in re.findall(r"hermes (?:--tui )?--resume (\S+)", shown)}
        side.frames.append(f"=== exit status {code}; resume lines: {sorted(resumes)}")
    elif verb == "replay":
        messages = [m for m in side.requests()[-1]["messages"] if m["role"] != "system"]
        side.frames.append("=== the conversation the next turn carried\n" + clean(json.dumps(
            [{"role": m["role"], "content": m.get("content"), "calls": [c["function"]["name"] for c in
                                                                        m.get("tool_calls") or ()]}
             for m in messages], sort_keys=True, ensure_ascii=False)))
    elif verb == "results":  # what the model was told each tool call returned
        rows = [json.dumps(m.get("content"), ensure_ascii=False)
                for body in side.requests()[-1:] for m in body.get("messages", []) if m.get("role") == "tool"]
        side.frames.append("=== tool results in the last request\n" + clean("\n".join(rows)))
    elif verb == "sent":
        texts = [as_intended(user_texts(body)) if side.main else user_texts(body) for body in side.requests()]
        side.frames.append("=== user messages the model received\n" + clean("\n".join(
            f"request {n}: {json.dumps(sent, ensure_ascii=False)}" for n, sent in enumerate(texts, start=1))))
    elif verb == "consent":
        config = (side.run / "home" / "config.yaml").read_text()
        block = re.search(r"^telemetry:\n(?:[ ]+.*\n)+", config, re.M)
        side.frames.append("=== telemetry kept in config.yaml\n" + (block[0] if block else "(none)"))
    else:
        raise ValueError(verb)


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
            argv, env = side.command(["chat", "-q", prompt, "-Q"])
            done = subprocess.run(argv, env=env, cwd=run / "work", stdin=subprocess.DEVNULL, capture_output=True,
                                  text=True, timeout=300, check=False)
            found = re.search(r"session_id: (\S+)", done.stderr)
            side.frames.append(f"=== prepared with chat -q {prompt!r} -Q (status {done.returncode}, "
                               f"{'a session id' if found else 'no session id'})")
            args = [found.group(1) if found and a == "$PRIOR" else a for a in args]
        argv, env = side.command(args)
        with Terminal.spawn(argv, env=env, cwd=run / "work", columns=COLUMNS, lines=LINES) as term:
            try:
                for verb, arg in scenario.steps:
                    act(term, side, verb, arg, clean)
            except Timeout as stop:
                side.frames.append(f"=== driver stopped: {str(stop).splitlines()[0]}\n{clean(term.transcript())}")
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
    "busy-interrupt": "agent/tools (core): main yields a running foreground command to the background when a message "
                      "interrupts the turn (463292351f, terminal_tool `yielded_to_background`, notify_on_complete); "
                      "here the message waits for the command to finish (plans/core-v1.md, From terminal)",
    "clarify-interrupted": "agent (core): a clarify cut off by Ctrl+C tells the model `notice: the turn was "
                           "stopped (interrupted)` (agent/questions.py `cancelled`); main's surfaces answer a "
                           "cancelled clarify with no notice (gateway/session_clarify_batch.py) "
                           "(plans/core-v1.md, From terminal)",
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
