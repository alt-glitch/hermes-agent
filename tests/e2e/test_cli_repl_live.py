"""Live: the interactive REPL (`hermes` with no arguments) against a real model on OpenRouter, in a
pseudo-terminal, `main` and this build driven by the same keystrokes, each in a fresh home with the
model named in config.yaml as a user would. It covers what the scripted fake cannot show: real
streaming and markdown, a real tool call that asks for approval, Ctrl+C mid-stream, typing while
busy, `/model` to another vendor, `/compress` `/undo` `/usage`, a 200-line paste, a resize while
streaming, and leaving then `--resume`.

A model is not deterministic, so nothing here compares words: each scenario writes both programs'
transcripts (normalized as the differential normalizes them) and a skeleton of each (the kinds of
rows in order: rules, echoes, answer boxes, tool rows, notices, panels, the status line's segments)
under `$HERMES_LIVE_OUT/<scenario>/`, for a person to read side by side. The assertions are only
what must hold on both sides whatever the model says (the turn finished, the prompt came back).

Opt-in: runs only with `HERMES_LIVE=1`, the operator's key file and `HERMES_MAIN`. The key is read
from the file into the environment of the one `hermes` process that needs it (never this process's
environment, never a file in the home); after each run the run directory is searched for it.

    HERMES_LIVE=1 HERMES_MAIN=<main checkout> pytest tests/e2e/test_cli_repl_live.py -k markdown
"""

import os
import re
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
import test_cli_repl_vs_main as differential
from main_tree import hermes, launcher, requires_main
from tests.e2e.repl_pty import Terminal, Timeout

KEY_FILE = Path("/home/dev/workspaces/_refs/secrets/openrouter.env")
OUT = Path(os.environ.get("HERMES_LIVE_OUT", "/home/dev/workspaces/_refs/tmp/cli-live"))
pytestmark = [
    pytest.mark.skipif(os.environ.get("HERMES_LIVE") != "1" or not KEY_FILE.exists(),
                       reason="live: set HERMES_LIVE=1 with the operator's key file present"),
    requires_main, pytest.mark.platforms("linux"),
]

MODEL = "openai/gpt-4.1-nano"             # streams, calls tools, $0.10/M in
OTHER = "google/gemini-2.5-flash-lite"     # another vendor for `/model`, $0.10/M in
# No side calls a person would not see: the derived title stays, no background review.
QUIET = ("auxiliary:\n  title_generation:\n    model_upgrade_enabled: false\n"
         "  background_review:\n    enabled: false\n")
NORMALIZE = (*differential.BASE, "spinner")
COLUMNS, LINES = 100, 30

Step = tuple[str, Any]


@dataclass(frozen=True)
class Scenario:
    steps: tuple[Step, ...]
    then: tuple[Step, ...] = ()        # a second run in the same home: `hermes --resume <id>` of the first
    config: str = ""
    must_show: tuple[str, ...] = ()    # text both programs show, whatever the model said


def turn(text: str) -> tuple[Step, ...]:
    return (("type", text), ("keys", ("enter",)), ("settle", None))


# Without "no tools" the model writes the lines with `execute_code` and nothing streams.
SEA = "Without using any tool, write 120 short numbered lines about the sea, one per line, nothing else."
COUNT = "Without using any tool, count from 1 to 300 in your reply, one number per line, nothing else."
PASTE = "\n".join(f"row {n:03d} of the pasted block" for n in range(1, 201))

SCENARIOS: dict[str, Scenario] = {
    "markdown": Scenario((("ready", None), *turn(
        "Reply with a heading, a 3-item bulleted list of fruits with one in **bold**, then a python code block of "
        "exactly 3 lines. Nothing else."), ("snap", "reply")), must_show=("☤ Hermes",)),
    "approval": Scenario((
        ("ready", None),
        ("type", "Use the terminal tool to run exactly: rm -rf ./scratch-live-dir"), ("keys", ("enter",)),
        ("panel", "Dangerous Command"), ("sleep", 1.2), ("snap", "asked"),
        ("keys", ("down", "down", "down", "enter")), ("settle", None), ("snap", "denied"),
        ("type", "Run it again with the terminal tool, exactly the same command."), ("keys", ("enter",)),
        ("panel", "Dangerous Command"), ("sleep", 1.2),
        ("keys", ("enter",)), ("settle", None), ("snap", "allowed")),
        # `main`'s default (`smart`) lets a guardian model approve the command unasked; ask the person.
        config="approvals:\n  mode: manual\n"),
    "ctrl-c": Scenario((
        ("ready", None), ("type", COUNT), ("keys", ("enter",)),
        ("wait", re.compile(r"^2\d$", re.M)), ("keys", ("ctrl-c",)), ("sleep", 1.0), ("settle", None),
        ("snap", "interrupted"), *turn("Reply with the single word: ready"), ("snap", "next"))),
    "busy": Scenario((
        ("ready", None), ("type", SEA), ("keys", ("enter",)), ("wait", re.compile(r"^\s*5\.", re.M)),
        ("type", "Stop that and just say: done"), ("keys", ("enter",)), ("sleep", 0.6), ("snap", "typed-while-busy"),
        ("settle", None), ("snap", "after"))),
    "model-switch": Scenario((
        ("ready", None), *turn("Reply with the single word: one"),
        ("type", f"/model {OTHER}"), ("keys", ("enter",)), ("idle", 3000), ("snap", "switched"),
        *turn("Reply with the single word: two"), ("snap", "after"))),
    "compress-undo-usage": Scenario((
        ("ready", None), *turn("Remember the word kiwi. Reply with: noted"),
        *turn("Remember the word plum too. Reply with: noted"),
        ("type", "/compress"), ("keys", ("enter",)), ("settle", None), ("snap", "compressed"),
        ("type", "/undo"), ("keys", ("enter",)), ("idle", 2000), ("snap", "undone"),
        ("keys", ("ctrl-u",)), ("type", "/usage"), ("keys", ("enter",)), ("idle", 2000), ("snap", "usage"))),
    "paste-200": Scenario((
        ("ready", None), ("type", "How many rows are in this block? Reply with just the number. "),
        ("paste", PASTE), ("idle", 1000), ("snap", "draft"), ("keys", ("enter",)), ("settle", None),
        ("snap", "reply"))),
    "resize": Scenario((
        ("ready", None), ("type", SEA), ("keys", ("enter",)), ("wait", re.compile(r"^\s*8\.", re.M)),
        ("resize", (72, LINES)), ("settle", None), ("snap", "narrow"),
        ("resize", (COLUMNS, LINES)), ("idle", 1500), ("snap", "wide-again"))),
    "resume": Scenario(
        (("ready", None), *turn("Remember the word kiwi. Reply with: noted"), ("keys", ("ctrl-d",)), ("exit", None)),
        then=(("ready", None), ("idle", 1500), ("snap", "resumed"),
              *turn("Which word did I ask you to remember? One word."), ("snap", "answered")),
        must_show=("hermes --resume",)),
}


def _key() -> str:
    for line in KEY_FILE.read_text().splitlines():
        name, _, value = line.partition("=")
        if name.strip() == "OPENROUTER_API_KEY":
            return value.strip().strip("'\"")
    raise RuntimeError("no OPENROUTER_API_KEY line in the key file")


# -- one side ----------------------------------------------------------------------------------------

@dataclass
class Run:
    main: bool
    root: Path
    frames: list[str] = field(default_factory=list)
    raw: str = ""

    def command(self, args: list[str]) -> tuple[list[str], dict[str, str]]:
        env = {"HOME": str(self.root / "u"), "HERMES_HOME": str(self.root / "home"), "LANG": "C.UTF-8",
               "LC_ALL": "C.UTF-8", "TZ": "UTC", "TERM": "xterm-256color", "HERMES_NO_UPDATE_CHECK": "1",
               "XDG_CACHE_HOME": str(self.root / "cache"), "XDG_CONFIG_HOME": str(self.root / "u" / ".config"),
               "OPENROUTER_API_KEY": _key()}
        if self.main:
            env.update(PATH="/usr/bin:/bin", BENCH_HOME=env["HERMES_HOME"], BENCH_CWD=str(self.root / "work"))
            return [str(launcher()), str(hermes()), *args], env
        env["PATH"] = os.environ.get("PATH", "/usr/bin:/bin")
        if runtime := os.environ.get("HERMES_RUNTIME_DIR"):
            env["HERMES_RUNTIME_DIR"] = runtime
        return [str(differential.NEW), "--cli", *args], env   # the line REPL: bare `hermes` opens the terminal UI


def prepare(root: Path, scenario: Scenario) -> None:
    for name in ("home", "work", "u", "cache"):
        (root / name).mkdir(parents=True, exist_ok=True)
    (root / "home" / "config.yaml").write_text(
        f"model:\n  provider: openrouter\n  default: {MODEL}\n" + differential.ANSWERED + QUIET + scenario.config)


def status_row(term: Terminal) -> str:
    rows = [row for row in term.screen_lines() if differential.STATUS_ROW.match(row)]
    return rows[-1] if rows else ""


def settle(term: Terminal) -> None:
    """Wait for the turn to end: no spinner on the screen and nothing drawn for 3 s (a running turn's
    spinner repaints many times a second; the status line may be too long to show its idle clock)."""
    term.wait_idle(1000, timeout=60)   # the turn's first frames, then the stronger check below
    term.wait_for(lambda t: t.idle_for() >= 3.0 and not any(differential.SPINNER.search(row)
                                                              for row in t.screen_lines()),
                  timeout=180, what="the turn to end")


def act(term: Terminal, run: Run, verb: str, arg: Any, clean: Callable[[str], str]) -> None:
    if verb == "ready":
        term.wait_text(differential.PROMPT, timeout=150, screen_only=True)
        term.wait_idle(1000, timeout=60)
    elif verb == "type":
        term.type(str(arg), per_key=0.01)
        term.wait_idle(int(differential.KEY_GAP * 1000))   # the echo has settled
    elif verb == "keys":
        term.wait_idle(int(differential.KEY_GAP * 1000))
        term.press(*arg, gap=differential.KEY_GAP)
    elif verb == "paste":
        term.paste(str(arg))
    elif verb == "wait":
        term.wait_text(arg, timeout=120)
    elif verb == "panel":   # a question's panel lives on the screen, never in the scrollback
        term.wait_text(arg, timeout=120, screen_only=True)
    elif verb == "idle":
        term.wait_idle(int(arg), timeout=120)
    elif verb == "sleep":   # a pause in the person's typing: the screen holds still that long
        term.wait_idle(int(float(arg) * 1000), timeout=120)
    elif verb == "settle":
        settle(term)
    elif verb == "resize":
        term.resize(*arg)
    elif verb == "snap":
        run.frames.append(f"=== {arg}\n{clean(term.transcript())}")
    elif verb == "exit":
        code = term.wait_exit(60)
        run.raw += term.transcript()
        run.frames.append(f"=== after exit (status {code})\n{clean(term.transcript())}")
    else:
        raise ValueError(verb)


def drive(run: Run, steps: tuple[Step, ...], args: list[str], clean: Callable[[str], str]) -> None:
    argv, env = run.command(args)
    with Terminal.spawn(argv, env=env, cwd=run.root / "work", columns=COLUMNS, lines=LINES) as term:
        try:
            for verb, arg in steps:
                act(term, run, verb, arg, clean)
        except Timeout as stop:
            run.frames.append(f"=== driver stopped: {str(stop).splitlines()[0]}\n{clean(term.transcript())}")
        finally:
            run.raw += term.transcript()
            (run.root / f"pty{'-2' if args else ''}.raw").write_bytes(bytes(term.raw))


def run_side(main: bool, name: str, scenario: Scenario) -> Run:
    """Run one program in `OUT/name/run`, then keep that directory as `OUT/name/{main,new}-run`."""
    side = "main" if main else "new"
    root = OUT / name / "run"
    kept = root.with_name(f"{side}-run")
    for old in (root, kept):
        differential.stop_daemons(old)
        if old.exists():
            shutil.rmtree(old)
    root.mkdir(parents=True)
    run = Run(main, root)
    clean = differential.normalizer(NORMALIZE, root)
    try:
        prepare(root, scenario)
        drive(run, scenario.steps, [], clean)
        if scenario.then:
            found = re.search(r"hermes --resume (\S+)", run.raw.replace("\n", " "))
            run.frames.append(f"=== resumed with {'an id' if found else 'no id'}\n")
            if found:
                drive(run, scenario.then, ["--resume", found.group(1)], clean)
    finally:
        differential.stop_daemons(root)
    key = _key().encode()
    leaked = [str(p) for p in root.rglob("*") if p.is_file() and key in p.read_bytes()]
    root.rename(kept)
    assert not leaked, f"the key was written under the run directory: {leaked}"
    return run


# -- the skeleton ------------------------------------------------------------------------------------

def skeleton(text: str) -> str:
    """The kinds of rows in order, consecutive model text folded into one `text` row."""
    kinds: list[str] = []
    for row in text.split("\n"):
        kind = _kind(row)
        if kind == "text" and kinds and kinds[-1] == "text":
            continue
        kinds.append(kind)
    return "\n".join(kinds)


def _kind(row: str) -> str:
    stripped = row.strip()
    if row.startswith("==="):
        return row
    if not stripped:
        return "blank"
    if set(stripped) == {"─"}:
        return f"rule {len(stripped)}"
    if re.fullmatch(r"─+ .+ ─", stripped):
        return "rule with title"
    if differential.STATUS_ROW.match(row):
        return "status: " + " · ".join(_segment(s) for s in re.split(r" · | │ ", stripped.split("  ")[0]))
    if stripped[0] in "╭╰│┌└├":
        return f"box {stripped[0]}"
    if row.startswith(f"{differential.PROMPT} "):
        return "echo"
    if stripped.startswith(("⚡", "↪", "⏩", "✗", "✓", "(tip)", "⚠")):
        return "notice: " + re.sub(r"'.*'|\d+", "…", stripped)[:60]
    if stripped == "☤ Hermes":
        return "answer"
    if re.match(r"^\S+ (?:\$|[A-Z][a-z]+ )", stripped) and not stripped[0].isalnum():
        return "tool row"
    return "text"


def _segment(segment: str) -> str:
    return re.sub(r"\d+(?:\.\d+)?", "N", segment)


# -- the test ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("name", list(SCENARIOS))
def test_live_repl(name: str) -> None:
    scenario = SCENARIOS[name]
    out = OUT / name
    out.mkdir(parents=True, exist_ok=True)
    runs = {side: run_side(side == "main", name, scenario) for side in ("main", "new")}
    for side, run in runs.items():
        text = "\n".join(run.frames)
        (out / f"{side}.txt").write_text(text)
        (out / f"{side}.skeleton.txt").write_text(skeleton(text))
    for side, run in runs.items():
        text = "\n".join(run.frames)
        assert "=== driver stopped" not in text, f"{side}: {text[text.find('=== driver stopped'):][:400]}"
        for needle in scenario.must_show:
            assert needle in run.raw or needle in text, f"{side} never showed {needle!r}"
