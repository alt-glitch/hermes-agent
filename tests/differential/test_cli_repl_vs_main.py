"""The interactive REPL (`hermes`, `hermes chat`), differential: the same keystrokes through main and
through new code, in a pseudo-terminal, with `tests/e2e/fake_provider.py` as the model.

Each scenario prepares a home (config.yaml naming the fake provider, `.env` with a fake key, the
shared-metrics question already answered unless the scenario is about it), runs main in a 100x30
pty, then new code in the same directory (so paths, and paths the program truncates, are equal),
and compares the frames each run recorded. A frame is the terminal's transcript (scrollback, then
the visible screen; `tests/e2e/repl_pty.py`) at a named point, after the named normalizations; or
the user messages the model received; or, for `chat -q`, stdout, stderr and the exit status.
Normalizations are listed per scenario: `version`, `session` (ids), `durations` (timers, rates),
`times` (clock times, dates), `paths` (the run directory), `ports`, `tips` (the random startup
tip), `placeholder` (the random composer example), `spinner` (rows holding a spinner frame).

Main starts a gateway daemon per home; it is stopped after each run, and main's first start in a
fresh home takes several seconds. Recorded frames go to `$HERMES_REPL_RECORD/{main,new}/<name>.txt`
(a temporary directory when unset), so a failing scenario leaves both sides to read. Runs live in
`$HERMES_REPL_RUNS/<name>` (else the test's tmp_path). `HERMES_REPL_NEW` overrides the command that
starts new code. With `HERMES_REPL_STYLED=1` a frame row that no normalization touched is compared
with its colors and attributes (`{fg=..,bold}` tags), so the skin's look is judged too.

Not covered: colors unless HERMES_REPL_STYLED is set (and never on rows with a timer or a random
text); timing (how fast anything appears, spinner cadence, mid-turn frames are taken at a moment,
so their content is only as stable as the moment); other terminal sizes and resizes; mouse;
image protocols and the alternate screen; terminals that answer OSC 11 or the kitty keyboard
query (this emulator answers only cursor-position and device-attribute queries); locales other
than C.UTF-8; and anything a scenario does not type.
"""

import contextlib
import difflib
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from main_tree import environment, hermes, launcher, requires_main
from tests.differential.intended import as_intended
from tests.e2e import fake_provider
from tests.e2e.repl_pty import Terminal, Timeout
from tests.integration.own_store import link_tree

pytestmark = [requires_main, pytest.mark.platforms("linux")]

REPO = Path(__file__).resolve().parents[2]
NEW = Path(sys.executable).parent / "hermes"
COLUMNS, LINES = 100, 30
ANSWERED = "telemetry:\n  shared_metrics:\n    enabled: false\n    send: false\n    offer_version: 2\n"
BASE = ("version", "session", "durations", "times", "paths", "ports", "tips", "placeholder", "titles", "estimate")
KEY_GAP = 0.15  # slower than main's paste-burst window (50 ms), so a key counts as typed, not pasted


# -- scenarios ---------------------------------------------------------------------------------------

Step = tuple[str, Any]


@dataclass(frozen=True)
class Scenario:
    """Keystrokes and waits (`steps`), the model's script, and what the home holds."""

    steps: tuple[Step, ...]
    script: tuple[dict, ...] = ({"text": "Hello there, friend."},)
    config: str = ""
    answered: bool = True
    argv: tuple[str, ...] = ()
    normalize: tuple[str, ...] = BASE
    prepare: tuple[str, ...] = ()  # a `chat -q` turn run first in the same home; its session id is $PRIOR
    pty: bool = True
    files: tuple[tuple[str, str], ...] = ()  # (path under the home, text) written before the run
    empty_runtime: bool = False
    slow_read: bool = False


TURN = (("ready", None), ("type", "hello"), ("keys", ("enter",)), ("wait", "Hello there, friend."), ("settle", None))
SLOW_TOOL = {"delay": 2, "tool_calls": [{"name": "terminal", "arguments": {"command": "sleep 2; echo slow-done"}}]}
BUSY_SCRIPT = (SLOW_TOOL, {"text": "Finished first."}, {"text": "Answered second."})


def busy(last_reply: str, *, queued: bool = False) -> tuple[Step, ...]:
    """Send a turn whose tool call is slow, type a second message while it runs, wait for `last_reply`."""
    # Drawing the queue preview can take longer than the acknowledgement.
    preview = (("wait", "1. second"), ("wait", "This tip only shows once.")) if queued else (("sleep", 0.7),)
    return (("ready", None), ("type", "first"), ("keys", ("enter",)), ("requests", 1), ("sleep", 0.5),
            ("type", "second"), ("keys", ("enter",)), *preview, ("snap", "typed-while-busy"),
            ("wait", last_reply), ("settle", None), ("snap", "after"), ("sent", None))


LONG_REPLY = "\n".join(f"streamed line {n}" for n in range(1, 61))  # main streams whole lines only
PASTE3 = "alpha line\nbeta line\ngamma line"
PASTE8 = "\n".join(f"pasted row {n}" for n in range(1, 9))

START = (("ready", None), ("snap", "start"), ("keys", ("ctrl-d",)), ("exit", None))

SCENARIOS: dict[str, Scenario] = {
    "start-modern": Scenario(START),
    "start-without-runtime": Scenario(START, empty_runtime=True),
    "start-classic": Scenario((("ready", None), ("snap", "start"), ("keys", ("ctrl-d",)), ("exit", None)),
                              config="display:\n  cli_layout: classic\n"),
    "first-run-consent": Scenario((("wait", "No thanks"), ("idle", 800), ("snap", "offer"), ("keys", ("enter",)),
                                   ("ready", None), ("snap", "start")), answered=False),
    "text-turn": Scenario((*TURN, ("snap", "reply"), ("keys", ("up",)), ("idle", 500), ("snap", "history-up"),
                           ("sent", None))),
    # Force the accounting row on both clients and compare it, including its leading blank.
    "slow-reply": Scenario((*TURN, ("snap", "reply")), script=({"text": "Hello there, friend.", "delay": 2.2},),
                           normalize=(*BASE, "require-footer")),
    "text-turn-classic": Scenario((*TURN, ("snap", "reply")), config="display:\n  cli_layout: classic\n"),
    "cache-hit": Scenario((*TURN, ("snap", "reply")), script=({"text": "Hello there, friend.", "cached": 8},)),
    "markdown-reply": Scenario(
        (("ready", None), ("type", "show markdown"), ("keys", ("enter",)), ("wait", "closing line"), ("settle", None),
         ("snap", "reply")),
        script=({"text": "# Title\n\nSome **bold** and `code`.\n\n- one\n- two\n\n```python\nprint(1)\n```\n\n"
                         "| a | b |\n|---|---|\n| 1 | 2 |\n\nclosing line"},)),
    # Both terminals show a duration at 100 ms. Keep this call above that boundary.
    "tool-call": Scenario(
        (("ready", None), ("type", "run echo"), ("keys", ("enter",)), ("wait", "Ran it."), ("settle", None),
         ("snap", "reply"), ("sent", None)),
        script=({"tool_calls": [{"name": "terminal", "arguments": {"command": "sleep 0.2; echo hi-from-tool"}}]},
                {"text": "Ran it."})),
    "parallel-tools": Scenario(
        (("ready", None), ("type", "run two"), ("keys", ("enter",)), ("wait", "Ran both."), ("settle", None),
         ("snap", "reply"), ("sent", None)),
        script=({"tool_calls": [{"name": "terminal", "arguments": {"command": "sleep 0.2; echo first-call"}},
                                {"name": "read_file", "arguments": {"path": "notes.txt"}}]},
                {"text": "Ran both."}), slow_read=True),
    "multiline-alt-enter": Scenario(
        (("ready", None), ("type", "line one"), ("keys", ("alt-enter",)), ("type", "line two"),
         ("keys", ("alt-enter",)), ("type", "line three"), ("idle", 500), ("snap", "draft"), ("keys", ("enter",)),
         ("wait", "Hello there, friend."), ("settle", None), ("snap", "reply"), ("sent", None))),
    "paste-3-lines": Scenario(
        (("ready", None), ("paste", PASTE3), ("type", " typed after"), ("idle", 500), ("snap", "draft"),
         ("keys", ("enter",)), ("wait", "Hello there, friend."), ("settle", None), ("snap", "reply"), ("sent", None))),
    "paste-8-lines": Scenario(
        (("ready", None), ("paste", PASTE8), ("type", " typed after"), ("idle", 500), ("snap", "draft"),
         ("keys", ("enter",)), ("wait", "Hello there, friend."), ("settle", None), ("snap", "reply"), ("sent", None))),
    "ctrl-c-streaming": Scenario(
        (("ready", None), ("snap", "welcome"),
         ("type", "talk slowly"), ("keys", ("enter",)), ("wait", "streamed line 3"),
         ("keys", ("ctrl-c",)), ("sleep", 1.0), ("idle", 1500), ("snap", "interrupted"), ("sent", None)),
        # Leave time for the key gap and terminal redraw before the next chunk.
        script=({"text": LONG_REPLY, "chunk_delay": 0.6},),
        normalize=(*BASE, "spinner")),
    # Keep the replacement request in flight for the mid-run frame, even on a fast machine.
    "busy-interrupt": Scenario(busy("Finished first."), script=(SLOW_TOOL, {"delay": 3, "text": "Finished first."}),
                               normalize=(*BASE, "spinner"), config="display:\n  busy_input_mode: interrupt\n"),
    "busy-queue": Scenario(busy("Answered second.", queued=True), script=BUSY_SCRIPT, normalize=(*BASE, "spinner"),
                           config="display:\n  busy_input_mode: queue\n"),
    "busy-steer": Scenario(busy("Finished first."), script=BUSY_SCRIPT, normalize=(*BASE, "spinner"),
                           config="display:\n  busy_input_mode: steer\n"),
    "help": Scenario((("ready", None), ("type", "/help"), ("keys", ("enter",)), ("idle", 1000), ("snap", "help"))),
    "unknown-slash": Scenario((("ready", None), ("type", "/frobnicate"), ("keys", ("enter",)), ("idle", 1000),
                               ("snap", "after"))),
    "retired-slash": Scenario((("ready", None), ("type", "/sessions"), ("keys", ("enter",)), ("idle", 1000),
                               ("snap", "after"))),
    "exit-command": Scenario((*TURN, ("type", "/exit"), ("idle", 300), ("snap", "typed"), ("keys", ("enter",)),
                              ("exit", None))),
    "ctrl-d-exit": Scenario((*TURN, ("snap", "before"), ("keys", ("ctrl-d",)), ("exit", None))),
    "resume": Scenario((("ready", None), ("idle", 1000), ("snap", "start"), ("keys", ("ctrl-d",)), ("exit", None)),
                       script=({"text": "Noted: kiwi."}, {"text": "Hello there, friend."}),
                       prepare=("remember the word kiwi",), argv=("--resume", "$PRIOR")),
    "continue": Scenario((("ready", None), ("idle", 1000), ("snap", "start"), ("keys", ("ctrl-d",)), ("exit", None)),
                         script=({"text": "Noted: kiwi."}, {"text": "Hello there, friend."}),
                         prepare=("remember the word kiwi",), argv=("--continue",)),
    "chat-q": Scenario((), argv=("chat", "-q", "hello"), pty=False),
    "chat-Q": Scenario((), argv=("chat", "-q", "hello", "-Q"), pty=False),
}


CLARIFY = {"tool_calls": [{"name": "clarify", "arguments": {"questions": [
    {"question": "Which color should the logo be?", "choices": ["Teal", "Amber", "Plum"]}]}}]}
SKILL = ("skills/demo-keyed/SKILL.md", "---\nname: demo-keyed\ndescription: A demo skill that needs an API key.\n"
         "required_environment_variables:\n  - name: DEMO_API_KEY\n    prompt: Enter your Demo API key\n"
         "    help: Get one at https://example.com/keys\n---\n\n# Demo\n\nCall the demo API.\n")


def asked(text: str, opened: str, answer: tuple[Step, ...], reply: str) -> tuple[Step, ...]:
    """Send *text*, wait for the prompt (*opened* on screen), snap it, answer, wait for *reply*.
    A shown prompt repaints its countdown every second, so the screen is never idle while it waits."""
    return (("ready", None), ("type", text), ("keys", ("enter",)), ("wait", opened), ("sleep", 1.2),
            ("snap", "asked"), *answer, ("wait", reply), ("settle", None), ("snap", "answered"), ("sent", None),
            ("results", None))


SCENARIOS.update({  # prompts a tool puts to the user mid-turn
    "clarify": Scenario(asked("design a logo", "Other (type your answer)", (("keys", ("down", "enter")),),
                              "Amber it is."), script=(CLARIFY, {"text": "Amber it is."}),
                        normalize=(*BASE, "spinner")),
    "clarify-interrupted": Scenario(
        (("ready", None), ("snap", "welcome"),
         ("type", "design a logo"), ("keys", ("enter",)), ("wait", "Other (type your answer)"),
         ("sleep", 1.2), ("keys", ("ctrl-c",)), ("sleep", 1.0), ("idle", 1500), ("snap", "stopped"),
         ("type", "are you there?"), ("keys", ("enter",)), ("wait", "Amber it is."), ("settle", None),
         ("snap", "next"), ("sent", None), ("replay", None)),
        script=(CLARIFY, {"text": "Amber it is."}), normalize=(*BASE, "spinner")),
    "approval": Scenario(asked("clean up", "Dangerous Command", (("keys", ("enter",)),), "Removed it."),
                         script=({"tool_calls": [{"name": "terminal", "arguments": {"command": "rm -rf scratch-dir"}}]},
                                 {"text": "Removed it."}), normalize=(*BASE, "spinner")),
    "secret": Scenario(asked("load the demo skill", "Skill Setup Required", (("type", "abc123"), ("keys", ("enter",))),
                             "Key saved."),
                       script=({"tool_calls": [{"name": "skill_view", "arguments": {"name": "demo-keyed"}}]},
                               {"text": "Key saved."}), normalize=(*BASE, "spinner"), files=(SKILL,)),
})

# Exact context readings for these scripted calls. Main's gateway counts its private
# _db_persisted flag. Our display uses the standalone agent's reading (REASONS.md).
CONTEXT = {
    "tool-call": (89, 78),
    "parallel-tools": (159, 143),
    "busy-steer": (158, 147),
    "clarify": (121, 109),
    "clarify-interrupted": (127, 118),
    "approval": (110, 98),
}


def slash(*lines: str) -> tuple[Step, ...]:
    """Type each slash line and wait for its answer to settle."""
    return tuple(step for line in lines for step in (("type", line), ("keys", ("enter",)), ("idle", 800)))


NO_CONFIRM = "approvals:\n  destructive_slash_confirm: false\n"
SCENARIOS.update({  # slash commands, one scenario per handler group (hermes.cli.slash)
    "slash-help-skills": Scenario((("ready", None), *slash("/help skills", "/help queue"), ("snap", "after"))),
    "slash-session-idle": Scenario((("ready", None), *slash(
        "/history", "/title", "/title  My   chat ", "/title", "/retry", "/undo x", "/undo", "/stop", "/resume",
        "/resume 9", "/resume nope", "/exit now", "/profile"), ("snap", "after"))),
    "slash-settings": Scenario((("ready", None), *slash(
        "/busy", "/busy steer", "/busy", "/busy bogus", "/verbose", "/verbose new", "/verbose bogus", "/sb", "/sb",
        "/ts", "/ts status", "/ts off", "/ts maybe", "/skin", "/skin nope", "/skin mono", "/reasoning",
        "/reasoning hide", "/reasoning full", "/reasoning bogus"), ("snap", "after"))),
    "slash-after-turn": Scenario(
        (*TURN, *slash("/history", "/title", "/title Kiwi talk", "/title", "/resume", "/resume Kiwi talk"),
         ("snap", "after"), *slash("/new now Fresh one", "/title", "/history", "/resume", "/resume 1"),
         ("snap", "new")),
        script=({"text": "Noted: kiwi."}, {"text": "Hello there, friend."}),
        prepare=("remember the word kiwi",), config=NO_CONFIRM),
    "slash-queue-busy": Scenario(  # typed while a slow tool runs: a spinner never lets the screen idle
        (("ready", None), ("type", "first"), ("keys", ("enter",)), ("requests", 1), ("sleep", 0.5),
         *(step for line in ("/queue second", "/queue third", "/queue list", "/queue edit 9 changed", "/queue rm 9",
                             "/queue rm x", "/queue list")
           for step in (("type", line), ("keys", ("enter",)), ("sleep", 0.4))),
         ("snap", "queued"), ("wait", "Answered third."), ("idle", 2500), ("snap", "after"), ("sent", None)),
        script=({"delay": 2, "tool_calls": [{"name": "terminal", "arguments": {"command": "sleep 12"}}]},
                {"text": "Finished first."}, {"text": "Answered second."}, {"text": "Answered third."}),
        normalize=(*BASE, "spinner")),
    "slash-confirm": Scenario(
        (*TURN, ("type", "/new"), ("keys", ("enter",)), ("idle", 800), ("snap", "asked"),
         ("keys", ("down", "down", "enter")), ("idle", 800), ("snap", "cancelled"),
         *slash("/reset"), ("keys", ("enter",)), ("idle", 1000), ("snap", "reset"))),
})


# -- normalization -----------------------------------------------------------------------------------

SPINNER = re.compile(r"(?:^|\s)[\u280b\u2819\u2839\u2838\u283c\u2834\u2826\u2827\u2807\u280f] \S")  # a spinner frame
PROMPT = "\u276f"  # the composer's glyph


def _placeholders() -> list[str]:
    """The composer's example prompts, from the English catalog (data both sides ship)."""
    text = (REPO / "locales" / "en.yaml").read_text(encoding="utf-8")
    block = re.search(r"^  placeholder:\n((?:    p\d+: .*\n)+)", text, re.M)
    return [json.loads(v) for v in re.findall(r'^    p\d+: (".*")$', block.group(1), re.M)] if block else []


def _startup_bar(bar: str, work: Path) -> str:
    """Validate the path and padding against the *actual* clock before comparing clocks.

    At 100 columns an idle fake-model bar has twelve spare cells at 9s, eleven at 10s.
    Main's cli_modern_layout.status_line_fragments only shows the path with twelve or more.
    All characters in these test fixtures occupy one terminal cell.
    """
    hints = "/ commands · @ files · ! shell"
    left = re.match(r" ☤ fake-model · ctx -- · \[░{10}\] -- · \d+s · ⏲ \d+s", bar)
    if not left or not bar.endswith(hints):
        return bar
    room = COLUMNS - len(left[0]) - len(hints) - 6
    path = str(work)
    label = "" if room < 12 else " · " + (path if len(path) <= room else "…" + path[-(room - 1):])
    assert bar == (left[0] + label).ljust(COLUMNS - len(hints) - 1) + hints
    return left[0] + " " + hints


def test_startup_directory_disappears_only_at_the_twelve_cell_boundary() -> None:
    work = Path("/temporary-directory/run/work")
    bar = " ☤ fake-model · ctx -- · [░░░░░░░░░░] -- · {}s · ⏲ 0s"
    hints = "/ commands · @ files · ! shell"
    early = bar.format(9) + " · …ry/run/work  " + hints
    late = bar.format(10) + " " * 16 + hints
    clean = normalizer(BASE, work.parent)
    assert clean(early) == clean(late)
    for wrong in (early.replace("ry/run/work", "xy/run/work"), bar.format(9) + " " * 17 + hints,
                  early.replace("9s", "10s")):
        with pytest.raises(AssertionError):
            clean(wrong)


def test_only_the_complete_slow_reply_footer_can_vary(tmp_path: Path) -> None:
    clean = normalizer(BASE, tmp_path)
    end = "Hello\n" + "─" * 40 + "\n"
    title = "─" * 87 + " Fake title ─\n"
    row = "─ 2.0s · 7:02 AM\n"
    fast = clean(end + title)
    assert clean(end + "\n" + row + title) == fast
    for changed in (row, "\n", "\n\n" + row, "\n" + row + "\n", "\n" + row.replace("2.0s", "1.9s"),
                    "\n" + row.replace("2.0s", "60.1s"), "\n" + row.replace(" · ", " · called 1 tool · ")):
        assert clean(end + changed + title) != fast


@pytest.mark.parametrize("command", ["status", "usage"])
def test_timed_footer_before_a_slash_command_preserves_the_command_boundary(tmp_path: Path, command: str) -> None:
    clean = normalizer(BASE, tmp_path)
    strict = normalizer((*BASE, "require-footer"), tmp_path)
    answer = "Hello\n" + "─" * 40 + "\n"
    timer = "\n─ 2.0s · 7:02 AM\n"
    marker = f"\n⚙️  /{command}\n"
    fast = answer + marker
    timed = answer + timer + marker
    assert clean(timed) == clean(fast)
    assert strict(timed) != strict(fast)
    for wrong in (marker[1:], "\n" + marker, marker.replace("⚙️", "⚠️"), "\nnormal text\n"):
        assert clean(answer + timer + wrong) != clean(answer + wrong)
    assert clean(answer + timer.replace("2.0", "1.9") + marker) != clean(fast)
    assert clean(answer + timer.replace(" · ", " · called 1 tool · ") + marker) != clean(fast)


def normalizer(names: tuple[str, ...], run: Path) -> Callable[[str], str]:
    """A function that applies the named normalizations to a frame's text."""
    placeholders = sorted(_placeholders(), key=len, reverse=True)
    subs: list[tuple[re.Pattern[str], str]] = []
    if "paths" in names:
        subs += [(re.compile(re.escape(str(run / "home"))), "$HERMES_HOME"),
                 (re.compile(re.escape(str(run / "work"))), "$WORK"),
                 (re.compile(re.escape(str(run / "u"))), "$USERHOME"),
                 (re.compile(re.escape(str(run))), "$RUN")]
    if "version" in names:
        subs += [(re.compile(r"v?git\.[0-9a-f]{7,}"), "$VERSION"), (re.compile(r"\(\d{4}\.\d+\.\d+\)"), "($DATE)"),
                 (re.compile(r"upstream [0-9a-f]{7,}"), "upstream $COMMIT"),
                 # the build label (a dirty worktree, commits carried past upstream) and the rule around it
                 (re.compile(r"^╭─.*Hermes Agent.*╮$", re.M), "╭─ $BUILD ─╮")]
    if "session" in names:
        subs += [(re.compile(r"local-(?:\n?[0-9a-f]){64}"), "$SESSION"),   # also an id the terminal wrapped
                 (re.compile(r"\b\d{8}_\d{6}_[0-9a-f]{6}\b"), "$SESSION"),
                 (re.compile(r"(Session:\s+)[0-9a-f]{8}\b"), r"\1$SID"),
                 # the banner's session cell, padded to the id's length (ids differ in format)
                 (re.compile(r"(Session: )\$(?:SID|SESSION) +"), r"\1$SID  ")]
    if "ports" in names:
        subs.append((re.compile(r"(127\.0\.0\.1|localhost):\d+"), r"\1:$PORT"))
    if "durations" in names:
        subs += [(re.compile(r"\b\d+(?:\.\d+)?\s?t/s\b"), "$N t/s"),
                 (re.compile(r"\b(?:\d+h ?)?(?:\d+m ?)?\d+(?:\.\d+)?(?:ms|s)\b"), "$T"),
                 (re.compile(r"\b\d+m\b(?= ago| elapsed)"), "$T"),
                 # `/usage` right-aligns the duration in 10 columns: its width is the time's, not the code's
                 (re.compile(r"(Session duration:) +\$T"), r"\1 $T")]
    if "times" in names:
        subs += [(re.compile(r"\b\d{4}-\d{2}-\d{2}\b"), "$DAY"), (re.compile(r"\b(paste_\d+_)\d{6}\b"), r"\1$HHMMSS"),
                 (re.compile(r"\b\d{1,2}:\d{2}(?::\d{2})?(?: ?[AP]M)?\b"), "$TIME"),
                 (re.compile(r"\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) \d{1,2}\b"), "$MON $D")]

    def timed_bar(match: re.Match[str]) -> str:
        # When a timer or a rate gains a digit, the same right-aligned label has one
        # space less, or the working directory loses its leftmost visible character.
        bar = _startup_bar(match[0], run / "work")
        clipped = re.search(r" · …(\S+/work)(?= |$)", bar)
        if clipped and str(run / "work").endswith(clipped[1]):
            bar = bar[:clipped.start(1)] + "$WORK" + bar[clipped.end(1):]
        return re.sub(r" +(?=─ Fake title$|enter (?:queue|steer|interrupt) · |/ commands · @ files)", " ", bar)

    def apply(text: str) -> str:
        if "durations" in names and "times" in names and "require-footer" not in names:
            # At two seconds a tool-free answer gains a timed row. The row *starts* with a
            # blank after the 40-cell rule. A slash echo owns the following blank.
            # Keep every other blank, tool count and short timer.
            text = re.sub(r"(?m)^(─{40}\n)\n─ (?:(?:[2-9]|[1-5][0-9])\.[0-9]|60\.0)s"
                          r" · (?:[1-9]|1[0-2]):[0-5][0-9] [AP]M\n(?=─|\n⚙️  /)", r"\1", text)
        if "durations" in names:
            text = re.sub(r"^ ☤ .*", timed_bar, text, flags=re.M)
        for pattern, replacement in subs:
            text = pattern.sub(replacement, text)
        if "tips" in names:  # the tip wraps; it runs to the next blank row
            text = re.sub(r"(✦ Tip: )[^\n]*(?:\n[^\n]+)*", r"\1$TIP", text)
        if "placeholder" in names:
            for example in placeholders:
                text = re.sub(rf"({PROMPT} ){re.escape(example)}$", r"\1$PLACEHOLDER", text, flags=re.M)
        if "spinner" in names:
            text = "\n".join("$SPINNER-ROW" if SPINNER.search(row) else row for row in text.split("\n"))
        return text

    return apply


# -- one run -----------------------------------------------------------------------------------------

def stop_daemons(root: Path) -> None:
    """End processes whose HERMES_HOME lies under `root` (main's per-home gateway daemon)."""
    marker = b"HERMES_HOME=" + str(root).encode()

    def holders() -> list[int]:
        found = []
        for environ in Path("/proc").glob("[0-9]*/environ"):
            with contextlib.suppress(OSError):
                if any(v.startswith(marker) for v in environ.read_bytes().split(b"\0")):
                    found.append(int(environ.parent.name))
        return found

    for sig in (signal.SIGTERM, signal.SIGKILL):
        for pid in holders():
            with contextlib.suppress(OSError):
                os.kill(pid, sig)
        deadline = time.monotonic() + 15
        while holders() and time.monotonic() < deadline:
            time.sleep(0.2)


def own_store(run: Path, shared: Path) -> Path:
    """`<run>/store/runtime`: the shared store *shared* (main's, from baseline.env) as a stock install holds it.

    Its entries are linked and its `facts.json` copied, with the cua-driver row a default install records (main's
    pm/packages.py `CuaDriver.default`) when the shared facts lack it: the rewrite's pm take-over drops main's
    `facts.json` from a store it converts, and the store main runs on was rebuilt without that row, so whether
    computer_use was offered depended on what other runs had done to a shared folder. No `uv-cache` sits beside
    it, so main seeds nothing from it.
    """
    store = run / "store" / "runtime"
    if store.exists():
        return store
    store.mkdir(parents=True)
    for entry in shared.iterdir():
        if entry.is_dir():
            (store / entry.name).symlink_to(entry.resolve(), target_is_directory=True)
    facts = json.loads((shared / "facts.json").read_text(encoding="utf-8"))
    if "cua-driver" not in facts["packages"]:
        rows = json.loads((shared / "store.json").read_text(encoding="utf-8"))["entries"]
        for name, row in rows.items():
            if row.get("package") == "cua-driver" and (shared / name).is_dir():
                # Linked file by file: an entry is the store's own folder, never a link out of it.
                (store / name).unlink()
                link_tree((shared / name).resolve(), store / name)
                kept = {key: row[key] for key in ("artifacts", "digest", "target", "version")}
                facts["packages"]["cua-driver"] = {**kept, "entry": name}
    (store / "facts.json").write_text(json.dumps(facts), encoding="utf-8")
    return store


@dataclass
class Side:
    """One program under test, in one run directory."""

    main: bool
    run: Path
    port: int = 0
    frames: list[str] = field(default_factory=list)
    empty_runtime: bool = False
    title_ready: threading.Event | None = None

    def command(self, args: list[str]) -> tuple[list[str], dict[str, str]]:
        env = {"HOME": str(self.run / "u"), "HERMES_HOME": str(self.run / "home"), "LANG": "C.UTF-8",
               "LC_ALL": "C.UTF-8", "TZ": "UTC", "TERM": "xterm-256color", "HERMES_NO_UPDATE_CHECK": "1",
               "XDG_CACHE_HOME": str(self.run / "cache"), "XDG_CONFIG_HOME": str(self.run / "u" / ".config")}
        # b.sh always loads baseline.env. Match its tool prerequisites even when pytest runs
        # outside n.sh. An empty PM store leaves the same executables on PATH on both sides.
        base = environment()
        shared = Path(base["HERMES_RUNTIME_DIR"])
        runtime = self.run / "empty-store" if self.empty_runtime else own_store(self.run, shared)
        if self.main:
            env.update(PATH="/usr/bin:/bin", BENCH_HOME=env["HERMES_HOME"], BENCH_CWD=str(self.run / "work"))
            override = ["/usr/bin/env", f"HERMES_RUNTIME_DIR={runtime}"]
            return [str(launcher()), *override, str(hermes()), *args], env
        env.update(PATH=base["PATH"], HERMES_RUNTIME_DIR=str(runtime),
                   PLAYWRIGHT_BROWSERS_PATH=base["PLAYWRIGHT_BROWSERS_PATH"])
        prefix = shlex.split(os.environ.get("HERMES_REPL_NEW", "")) or [str(NEW)]
        # Bare `hermes` here opens the terminal UI (plans/terminal.md MP7a); this judges the classic prompt.
        classic = ["--cli"] if not args or args[0].startswith("-") else []
        return [*prefix, *classic, *args], env

    def requests(self) -> list[dict]:
        log = self.run / "requests.jsonl"
        return [r["body"] for r in fake_provider.requests(log)
                if r["path"].rstrip("/").endswith("/chat/completions") and r["body"].get("tools")]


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


def run_plain(side: Side, args: list[str], clean: Callable[[str], str]) -> tuple[str, str, int]:
    argv, env = side.command(args)
    done = subprocess.run(argv, env=env, cwd=side.run / "work", stdin=subprocess.DEVNULL, capture_output=True,
                          text=True, timeout=300, check=False)
    return clean(done.stdout), clean(done.stderr), done.returncode


def user_texts(body: dict) -> list[str]:
    texts = []
    for message in body.get("messages", []):
        if message.get("role") == "user":
            content = message.get("content")
            if isinstance(content, list):
                content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
            texts.append(str(content))
    return texts


def frame_text(term: Terminal, clean: Callable[[str], str], styled: bool) -> str:
    plain = term.transcript()
    text = clean(plain)
    if not styled:
        return text
    original = dict(zip(plain.split("\n"), term.transcript(styled=True).split("\n"), strict=False))
    return "\n".join(original.get(row, row) for row in text.split("\n"))


def delay_notes_open(side: Side, argv: list[str], env: dict[str, str]) -> None:
    """Cross the actual 100ms tool timer threshold on both machines regardless of disk load.
    Delay only the first open of this exercise's file. All reads and timers stay real.
    """
    hook = side.run / "slow-disk"
    hook.mkdir()
    (hook / "sitecustomize.py").write_text("""
import os, sys, time
folder = os.path.dirname(__file__)
target = os.path.abspath(os.path.join(folder, "..", "work", "notes.txt"))
seen = False
def on_open(event, args):
    global seen
    if seen or event != "open" or not isinstance(args[0], str) or not args[0].endswith("notes.txt"):
        return
    if os.path.abspath(args[0]) == target:
        seen = True
        time.sleep(0.2)
        with open(os.path.join(folder, "notes-opened"), "x") as proof:
            proof.write(target)
sys.addaudithook(on_open)
""")
    if side.main:
        argv[1:1] = ["/usr/bin/env", f"PYTHONPATH={hook}:{environment()['PYTHONPATH']}"]
    else:
        env["PYTHONPATH"] = str(hook)


def drive(side: Side, scenario: Scenario, clean: Callable[[str], str], args: list[str], styled: bool) -> None:
    """Run the scenario's steps against one program, appending frames as it goes."""
    argv, env = side.command(args)
    if scenario.slow_read:
        delay_notes_open(side, argv, env)
    with Terminal.spawn(argv, env=env, cwd=side.run / "work", columns=COLUMNS, lines=LINES) as term:
        try:
            for verb, arg in scenario.steps:
                act(term, side, verb, arg, clean, styled)
        except Timeout as stop:
            side.frames.append(f"=== driver stopped: {str(stop).splitlines()[0]}\n{clean(term.transcript())}")
        finally:
            (side.run / "pty.raw").write_bytes(bytes(term.raw))


def act(term: Terminal, side: Side, verb: str, arg: Any, clean: Callable[[str], str], styled: bool) -> None:
    if verb == "ready":  # the composer is drawn and the program has gone quiet
        term.wait_text(PROMPT, timeout=150, screen_only=True)
        term.wait_idle(800, timeout=60)
    elif verb == "type":
        term.type(str(arg), per_key=0.01)
        time.sleep(KEY_GAP)
    elif verb == "keys":
        time.sleep(KEY_GAP)
        term.press(*arg, gap=KEY_GAP)
    elif verb == "paste":
        term.paste(str(arg))
    elif verb == "wait":
        term.wait_text(str(arg), timeout=90)
    elif verb == "idle":
        term.wait_idle(int(arg), timeout=90)
    elif verb == "settle":
        # Main polls the title at most once per 1.5 s, and only on a repaint. Type and
        # erase a space after the poll interval so both frames include the final title.
        term.wait_idle(1650, timeout=90)
        term.type(" ", per_key=KEY_GAP)
        term.press("backspace")
        term.wait_idle(400, timeout=60)
    elif verb == "sleep":
        time.sleep(float(arg))
    elif verb == "requests":
        term.wait_for(lambda _: len(side.requests()) >= int(arg), timeout=90, what=f"{arg} model request(s)")
    elif verb == "snap":
        side.frames.append(f"=== {arg}\n{frame_text(term, clean, styled)}")
        if arg == "stopped" and side.title_ready is not None:
            side.title_ready.set()
    elif verb == "exit":
        code = term.wait_exit(60)
        side.frames.append(f"=== after exit (status {code})\n{frame_text(term, clean, styled)}")
    elif verb == "replay":
        messages = [m for m in side.requests()[-1]["messages"] if m["role"] != "system"]
        assert [m["role"] for m in messages] == ["user", "assistant", "tool", "assistant", "user"]
        assert messages[-2]["content"] == "[interrupt: no assistant output for this turn]"
        side.frames.append("=== resumed conversation\n" + json.dumps(messages, sort_keys=True))
    elif verb == "results":  # what the model was told each tool call returned
        rows = [json.dumps(m.get("content"), ensure_ascii=False)
                for body in side.requests()[-1:] for m in body.get("messages", []) if m.get("role") == "tool"]
        side.frames.append("=== tool results in the last request\n" + clean("\n".join(rows)) + "\n")
    elif verb == "sent":
        # `main`'s notices in the intended envelope (`contracts/intended/REASONS.md`, notices)
        texts = [as_intended(user_texts(body)) if side.main else user_texts(body) for body in side.requests()]
        rows = [f"request {n}: {json.dumps(sent, ensure_ascii=False)}" for n, sent in enumerate(texts, start=1)]
        side.frames.append("=== user messages the model received\n" + clean("\n".join(rows)) + "\n")
    else:
        raise ValueError(verb)


def run_side(main: bool, name: str, scenario: Scenario, root: Path, record: Path) -> str:
    """Run one side in `root/name/run`, then keep that directory as `root/name/{main,new}`."""
    run = root / name / "run"
    log = run / "requests.jsonl"
    run.mkdir(parents=True)
    # A concurrent title update in main can overwrite the interrupted prompt itself.
    # Release the actual auxiliary reply only after capturing that exact prompt.
    gate = threading.Event() if name == "clarify-interrupted" else None
    server = fake_provider.serve([dict(s) for s in scenario.script], log, aux_ready=gate)
    side = Side(main, run, port=server.server_address[1], empty_runtime=scenario.empty_runtime, title_ready=gate)
    clean = normalizer(scenario.normalize, run)
    styled = os.environ.get("HERMES_REPL_STYLED") == "1"
    try:
        prepare_home(side, scenario)
        args = list(scenario.argv)
        for prompt in scenario.prepare:
            out, err, code = run_plain(side, ["chat", "-q", prompt, "-Q"], lambda s: s)
            found = re.search(r"session_id: (\S+)", err)
            side.frames.append(f"=== prepared with chat -q {prompt!r} -Q (status {code}, "
                               f"{'a session id' if found else 'no session id'})\n")
            args = [found.group(1) if found and a == "$PRIOR" else a for a in args]
        if scenario.pty:
            drive(side, scenario, clean, args, styled)
        else:
            out, err, code = run_plain(side, args, clean)
            side.frames.append(f"=== status {code}\n--- stdout\n{out}--- stderr\n{err}")
    finally:
        if gate is not None:
            gate.set()
        server.shutdown()
        server.server_close()
        stop_daemons(run)
    run.rename(run.with_name("main" if main else "new"))
    text = "\n".join(side.frames)
    (record / ("main" if main else "new")).mkdir(parents=True, exist_ok=True)
    (record / ("main" if main else "new") / f"{name}.txt").write_text(text)
    return text


def interrupt_frames(text: str, *, main: bool) -> str:
    """Compare the full startup and each conversation, including scrollback.

    Main's Ctrl+C redraw can overwrite the last rows of the welcome banner.
    Check every surviving row against startup. The rewrite must retain them all.
    """
    welcome, *frames = text.split("\n=== ")
    banner, tip, _ = welcome.removeprefix("=== welcome\n").partition("✦ Tip: $TIP")
    assert tip
    expected = (banner + tip).splitlines()
    for i, frame in enumerate(frames):
        title, _, body = frame.partition("\n")
        if title in {"interrupted", "stopped", "next"}:
            prefix, rule, rest = body.partition("─" * 40 + f"\n{PROMPT} ")
            assert rule
            rows = prefix.rstrip("\n").splitlines()
            # Cancelling a clarification can leave a duplicate of the tool timer
            # over the banner. Its actual row below the prompt still has to match.
            if main and rows and rows[-1] == "─ $T · called 1 tool · $TIME":
                assert rest.splitlines().count(rows[-1]) == 1
                rows.pop()
            assert rows == expected[:len(rows)]
            assert len(expected) - len(rows) <= (14 if main else 0)
            frames[i] = title + "\n" + rule + rest
    return "\n=== ".join([welcome, *frames])


def clarify_titles(screen: str, requests: list[dict], *, main: bool) -> str:
    """Main may repaint the deferred title before the next question. DECISIONS.md
    requires the rewrite to wait for an answered turn before asking for a title.
    Check both title inputs and the exact order of every message-bearing call.
    """
    calls = [r["body"] for r in requests if r["body"].get("messages")]
    first, second = "design a logo", "are you there?"
    opening, followup = (True, [first]), (True, [first, second])
    expected = [opening, (False, [first]), followup] if main else [opening, followup, (False, [second])]
    assert [(bool(c.get("tools")), user_texts(c)) for c in calls] == expected
    title = calls[1 if main else 2]
    assert title["messages"][0]["content"].startswith("You name chat sessions.")

    before, stop_header, rest = screen.partition("\n=== stopped\n")
    stopped, next_header, after = rest.partition("\n=== next\n")
    assert stop_header and next_header
    local = " design a logo ─".rjust(COLUMNS, "─")
    upgraded = " Fake title ─".rjust(COLUMNS, "─")
    rows = stopped.split("\n")
    assert after.splitlines().count(upgraded) == 1 and local not in after.splitlines()
    if main and upgraded in rows:
        assert rows.count(upgraded) == 1 and local not in rows
        rows[rows.index(upgraded)] = local
    else:
        assert rows.count(local) == 1 and upgraded not in rows
    return before + stop_header + "\n".join(rows) + next_header + after


@pytest.fixture(scope="module")
def record() -> Path:
    if where := os.environ.get("HERMES_REPL_RECORD"):
        return Path(where)
    return Path(tempfile.mkdtemp(prefix="hermes-repl-record-"))


@pytest.mark.parametrize("name", list(SCENARIOS))
def test_repl_matches_main(name: str, record: Path, tmp_path: Path) -> None:
    root = Path(os.environ["HERMES_REPL_RUNS"]) if os.environ.get("HERMES_REPL_RUNS") else tmp_path
    scenario = SCENARIOS[name]
    stop_daemons(root / name)
    if (root / name).exists():
        shutil.rmtree(root / name)
    theirs = run_side(True, name, scenario, root, record)
    ours = run_side(False, name, scenario, root, record)
    if name in {"start-modern", "start-without-runtime"}:
        # The deferred driver only appears here when it is enabled but unavailable.
        assert theirs.count("computer_use:") == ours.count("computer_use:") == int(scenario.empty_runtime)
    if name == "parallel-tools":
        for arm, screen in (("main", theirs), ("new", ours)):
            proof = (root / name / arm / "slow-disk" / "notes-opened").read_text()
            assert proof == str((root / name / "run" / "work" / "notes.txt").absolute())
            assert screen.splitlines().count("💻 $ sleep 0.2 + 1 command  $T") == 1
            assert screen.splitlines().count("📖 Read notes.txt  $T") == 1
            sent = Side(arm == "main", root / name / arm).requests()
            assert len(sent) == 2
            tools = [json.loads(m["content"]) for m in sent[-1]["messages"] if m["role"] == "tool"]
            assert [tools[0]["output"], tools[1]["content"]] == ["first-call", "1|a note for read_file"]
    if name == "slow-reply":
        footer = "\n" + "─" * 40 + "\n\n─ $T · $TIME\n"
        assert theirs.count(footer) == ours.count(footer) == 1
    if name in {"ctrl-c-streaming", "clarify-interrupted"}:
        theirs = interrupt_frames(theirs, main=True)
        ours = interrupt_frames(ours, main=False)
    if name == "clarify-interrupted":
        theirs = clarify_titles(theirs, fake_provider.requests(root / name / "main" / "requests.jsonl"), main=True)
        ours = clarify_titles(ours, fake_provider.requests(root / name / "new" / "requests.jsonl"), main=False)
    if name == "ctrl-c-streaming":
        # Main can start the deferred title request on Ctrl+C. Keep the local
        # title and don't send another request after the user stopped the chat.
        sent = fake_provider.requests(root / name / "new" / "requests.jsonl")
        assert len([r for r in sent if r["body"].get("messages")]) == 1
        local = " talk slowly ─".rjust(COLUMNS, "─")
        upgraded = " Fake title ─".rjust(COLUMNS, "─")
        assert local in ours.splitlines()
        if upgraded in theirs.splitlines():
            sent = fake_provider.requests(root / name / "main" / "requests.jsonl")
            assert any("You name chat sessions." in str(r["body"].get("messages", "")) for r in sent)
            theirs = theirs.replace(upgraded, local)
        # Main prints this too, but the repaint can erase it from scrollback.
        hint = "⚡ Interrupting agent... (press Ctrl+C again to force exit)"
        assert hint.encode() in (root / name / "main" / "pty.raw").read_bytes()
        assert ours.count(hint) == 1
        if hint not in theirs:
            ours = ours.replace("\n" + hint + "\n", "")
    if name == "secret":
        # Main masks even the prompt glyph. Keep the key icon visible and
        # require the typed value to be absent from both screens and logs.
        placeholder = "type secret (hidden), Enter to submit · ESC to skip"
        assert "****" + placeholder in theirs
        assert f"🔑 {PROMPT} " + placeholder in ours
        theirs = theirs.replace("****" + placeholder, f"🔑 {PROMPT} " + placeholder)
        # The tool result includes the temporary skill directory, so its
        # length varies. Check the same private-flag overhead as above.
        reading = r"~([1-9]\d*)/256K"
        before, = re.findall(reading, theirs)
        after, = re.findall(reading, ours)
        assert int(before) - int(after) == 12
        theirs = theirs.replace(f"~{before}/256K", f"~{after}/256K")
        for side in ("main", "new"):
            run = root / name / side
            assert b"abc123" not in (run / "pty.raw").read_bytes()
            assert b"abc123" not in (run / "requests.jsonl").read_bytes()
            assert "DEMO_API_KEY=abc123" in (run / "home/.env").read_text()
    if name == "exit-command":
        # Main sometimes reserves all twelve rows of the previous "/" menu when
        # only /exit remains. Keep the suggestion, require the new menu to fit it.
        theirs = re.sub(r"(^ /exit [^\n]+\n)\n{11}(?= ☤ )", r"\1", theirs, flags=re.M)
    if name in CONTEXT:
        before, after = CONTEXT[name]
        assert f"~{before}/256K" in theirs and f"~{after}/256K" in ours
        theirs = theirs.replace(f"~{before}/256K", f"~{after}/256K")
    if ours != theirs:
        diff = "".join(difflib.unified_diff(theirs.splitlines(True), ours.splitlines(True), "main", "new", n=2))
        pytest.fail(f"{name}: the screens differ (main and new under {record})\n{diff[:6000]}")


def test_tool_timer_matches_main_at_the_display_boundary(tmp_path: Path) -> None:
    from hermes.cli.repl.display.toolrows import rows
    from hermes.cli.repl.display.view import View
    from hermes.core.i18n import Strings

    durations = [0, 0.099, 0.1, 1.0]
    probe = '''
import json, sys
from hermes_cli.cli_modern_layout import _ANSI_RE, tool_row
print(json.dumps([_ANSI_RE.sub("", tool_row("read_file", {"path": "notes.txt"}, t)) for t in json.load(sys.stdin)]))
'''
    home = tmp_path / "home"
    home.mkdir()
    raw = subprocess.check_output([launcher(), hermes().with_name("python"), "-c", probe],
                                  input=json.dumps(durations), text=True,
                                  env={"HOME": str(home), "BENCH_HOME": str(home), "PATH": "/usr/bin:/bin"})
    labels = Strings()
    view = View(labels, color=False)
    found = rows("read_file", '{"path":"notes.txt"}', "", False, labels)
    expected = ["📖 Read notes.txt" + tail for tail in ("", "", "  0.1s", "  1.0s")]
    assert json.loads(raw) == expected == [view.tool_rows(found, seconds) for seconds in durations]


@pytest.mark.parametrize("main", [True, False])
def test_simultaneous_title_redraw_cannot_replace_the_interrupted_prompt(main: bool) -> None:
    # Main's observed redraw inserted a second title, placeholder and partial status across the
    # prompt. It must still fail comparison, including when all the conversation words survive.
    welcome = "=== welcome\nWelcome\n✦ Tip: $TIP\n"
    prefix = welcome + "\n=== stopped\nWelcome\n✦ Tip: $TIP\n"
    rule = "─" * 40
    body = f"\n{PROMPT} design a logo\n{rule}\n❓ Clarify Which color should the logo be?  $T\n"
    assert interrupt_frames(prefix + rule + body, main=main) == welcome + "\n=== stopped\n" + rule + body
    overwritten = f"─ $T · called 1 tool · $TIME\n{rule} Fake title ─\n{PROMPT} $PLACEHOLDER\n{rule} ~0% · ◷ $T"
    with pytest.raises(AssertionError):
        interrupt_frames(prefix + overwritten + body, main=main)
