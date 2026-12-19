"""`hermes secrets bitwarden|onepassword setup` typed at a terminal, differential: the same home under `main` (b.sh)
and this build, each in a pty read through a terminal emulator (tests/e2e/repl_pty.py), with the stand-in `bws` and
`op` of test_cli_secrets_status_vs_main.py on PATH.

A person pastes the token at a masked prompt (`main`'s hermes_cli/secret_prompt.py: one `*` per key, never the
text), picks a region and a project by number, and setup tests the fetch and saves. Compared: the screen as a person
reads it (each side's folder written as `<side>`), the exit status, the `secrets:` block left in config.yaml, the
`.env` left, and which helper commands ran.
"""

import difflib
import json
import os
import sys
from collections.abc import Callable
from pathlib import Path

import pytest
from main_tree import environment, hermes, launcher, requires_main
from pty_pair import stop_daemons
from test_cli_secrets_status_vs_main import BWS, OP, PROJECT
from tests.e2e.repl_pty import Terminal

from hermes.core.config.env import EnvFile
from hermes.core.config.yaml import parse

pytestmark = [requires_main, pytest.mark.platforms("posix")]
NEW = Path(sys.executable).parent / "hermes"
OTHER = "11111111-2222-3333-4444-555555555555"
TERMINAL = {"COLUMNS": "100", "LINES": "60", "NO_COLOR": "1"}
TOKEN = "0.typed-token"

Steps = Callable[[Terminal], None]


def _run(main: bool, tmp: Path, vault: dict[str, object], args: list[str], steps: Steps,
         config: str = "", dotenv: str = "") -> tuple[int, str, dict[str, object] | None, dict[str, str], list[str]]:
    """One side in `<tmp>/side` (renamed to main/ours after: Rich wraps a long path where the column falls)."""
    side = tmp / "side"
    home, tools = side / "home", side / "tools"
    home.mkdir(parents=True)
    tools.mkdir()
    for name, text in (("bws", BWS), ("op", OP)):
        (tools / name).write_text(text)
        (tools / name).chmod(0o755)
    (tools / "vault.json").write_text(json.dumps(vault))
    (tools / "runs.log").write_text("")
    (home / "config.yaml").write_text("model:\n  default: some-model\n" + (f"secrets:\n{config}" if config else ""))
    (home / ".env").write_text(dotenv)
    if main:
        argv = [str(launcher()), "/usr/bin/env", f"PATH={tools}:{environment()['PATH']}", f"HOME={side}",
                *(f"{k}={v}" for k, v in TERMINAL.items()), str(hermes()), *args]
        env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")} | {"BENCH_HOME": str(home)}
    else:
        argv = [str(NEW), *args]
        env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "OP_", "BWS_"))} | TERMINAL | {
            "HERMES_HOME": str(home), "HOME": str(side), "PATH": f"{tools}:{os.environ['PATH']}"}
    try:
        with Terminal.spawn(argv, env=env, cwd=side, columns=100, lines=60) as term:
            steps(term)
            code = term.wait_exit(timeout=120)
            screen = term.transcript()
        if main:
            stop_daemons(side)
        block = (parse((home / "config.yaml").read_text()) or {}).get("secrets")
        left = EnvFile.parse((home / ".env").read_bytes()).raw
        runs = sorted(set((tools / "runs.log").read_text().splitlines()))
    finally:
        side.rename(tmp / ("main" if main else "ours"))
    return code, screen.replace(str(side), "<side>").rstrip(), block, left, runs


def _answer(term: Terminal, prompt: str, text: str) -> None:
    """Type *text* once *prompt* is on screen and the program has gone quiet (it is reading). A prompt asked again
    is waited for by what comes before it (`Out of range`), since its own text is already on screen."""
    term.wait_text(prompt)
    term.wait_idle(200)
    term.type(text)
    term.press("enter")


def _answers(*pairs: tuple[str, str]) -> Steps:
    def steps(term: Terminal) -> None:
        for prompt, text in pairs:
            _answer(term, prompt, text)
    return steps


def _token_region_project(region: str, project: str) -> Steps:
    def steps(term: Terminal) -> None:
        _answer(term, "Paste access token", TOKEN)
        _answer(term, "Select region", region)
        if region == "3":
            _answer(term, "Enter your Bitwarden server URL", "https://vault.example.com")
        _answer(term, "Select project", project)
    return steps


PROJECTS = [{"id": PROJECT, "name": "agents"}, {"id": OTHER, "name": "staging"}]
CASES: dict[str, tuple[dict[str, object], list[str], Steps]] = {
    "bw-us-second-project": ({"projects": PROJECTS, "bws": {"OPENAI_API_KEY": "sk-x"}},
                             ["secrets", "bitwarden", "setup"], _token_region_project("1", "2")),
    "bw-self-hosted": ({"projects": PROJECTS, "bws": {}}, ["secrets", "bitwarden", "setup"],
                       _token_region_project("3", "1")),
    "bw-a-wrong-number-first": ({"projects": PROJECTS, "bws": {"A_KEY": "x"}}, ["secrets", "bw", "setup"],
                                _answers(("Paste access token", TOKEN), ("Select region", "9"),
                                         ("Out of range", "2"), ("Select project", "1"))),
    "bw-token-flag-then-pick": ({"projects": PROJECTS, "bws": {}},
                                ["secrets", "bitwarden", "setup", "--access-token", TOKEN],
                                _answers(("Select region", "1"), ("Select project", "1"))),
}


def _same(theirs: tuple[object, ...], ours: tuple[object, ...]) -> None:
    screens = (str(theirs[1]).splitlines(), str(ours[1]).splitlines())
    diff = "\n".join(difflib.unified_diff(*screens, "main", "ours", lineterm=""))
    assert ours == theirs, f"{diff}\n{theirs[0::2]}\n{ours[0::2]}"


@pytest.mark.parametrize("case", CASES)
def test_setup_at_a_terminal_reads_and_saves_as_mains(tmp_path: Path, case: str) -> None:
    vault, args, steps = CASES[case]
    theirs, ours = (_run(main, tmp_path, vault, args, steps) for main in (True, False))
    _same(theirs, ours)
    if "--access-token" not in args:   # typed: one `*` per key on the screen, never the token
        assert TOKEN not in ours[1] and "*" * len(TOKEN) in ours[1], ours[1]


def _typo_then_fix(term: Terminal) -> None:
    term.wait_text("Paste new")
    term.wait_idle(200)
    term.type(TOKEN + "xy")
    term.press("backspace", "backspace", "enter")


def _ctrl_c_at(prompt: str, *before: tuple[str, str]) -> Steps:
    def steps(term: Terminal) -> None:
        for asked, text in before:
            _answer(term, asked, text)
        term.wait_text(prompt)
        term.wait_idle(200)
        term.type("0.half")
        term.press("ctrl-c")
    return steps


BITWARDEN = f"  bitwarden:\n    enabled: true\n    project_id: {PROJECT}\n    cache_ttl_seconds: 0\n"
ONEPASSWORD = "  onepassword:\n    enabled: true\n    cache_ttl_seconds: 0\n"
OLD = "BWS_ACCESS_TOKEN=0.old-token\n"
TOKENS: dict[str, tuple[dict[str, object], list[str], Steps, str, str]] = {
    "bw-typed": ({"projects": PROJECTS}, ["secrets", "bitwarden", "token"],
                 _answers(("Paste new access token", TOKEN)), BITWARDEN, OLD),
    "bw-typo-erased": ({"projects": PROJECTS}, ["secrets", "bitwarden", "token"], _typo_then_fix, BITWARDEN, OLD),
    "bw-empty": ({}, ["secrets", "bitwarden", "token"], _answers(("Paste new access token", "")),
                 BITWARDEN, OLD),
    "op-typed": ({"whoami": "Email: ana@example.com"}, ["secrets", "onepassword", "token"],
                 _answers(("Paste new token", TOKEN)), ONEPASSWORD, ""),
}


@pytest.mark.parametrize("case", TOKENS)
def test_a_token_typed_at_a_terminal_is_masked_and_stored_as_mains(tmp_path: Path, case: str) -> None:
    """`hermes secrets bitwarden|onepassword token` with no flag: the masked prompt (backspace takes a key back,
    Ctrl-C leaves `.env` as it was), the check, then `.env`."""
    vault, args, steps, config, dotenv = TOKENS[case]
    theirs, ours = (_run(main, tmp_path, vault, args, steps, config, dotenv) for main in (True, False))
    _same(theirs, ours)
    assert "0.half" not in str(ours[1]) and TOKEN not in str(ours[1])


STOPS: dict[str, tuple[dict[str, object], list[str], Steps, str, str]] = {
    "bw-token": ({}, ["secrets", "bitwarden", "token"], _ctrl_c_at("Paste new access token"), BITWARDEN, OLD),
    "op-token": ({}, ["secrets", "onepassword", "token"], _ctrl_c_at("Paste new token"), ONEPASSWORD, ""),
    "bw-setup-token": ({"projects": PROJECTS}, ["secrets", "bitwarden", "setup"], _ctrl_c_at("Paste access token"),
                       "", ""),
    "bw-setup-region": ({"projects": PROJECTS}, ["secrets", "bitwarden", "setup"],
                        _ctrl_c_at("Select region", ("Paste access token", TOKEN)), "", ""),
}


@pytest.mark.parametrize("case", STOPS)
def test_ctrl_c_at_a_prompt_writes_nothing_and_ends_plainly(tmp_path: Path, case: str) -> None:
    """Ctrl-C at any of these prompts leaves config.yaml and `.env` as `main` leaves them (untouched) and runs the
    same helpers. `main` then prints a Python traceback (KeyboardInterrupt out of its masked prompt or Rich's input);
    this build ends the line and exits 130, the shell's code for an interrupt."""
    vault, args, steps, config, dotenv = STOPS[case]
    theirs, ours = (_run(main, tmp_path, vault, args, steps, config, dotenv) for main in (True, False))
    assert ours[2:] == theirs[2:], (theirs[2:], ours[2:])
    assert "Traceback" in str(theirs[1]) and str(theirs[1]).endswith("KeyboardInterrupt"), theirs[1]
    assert ours[0] == 130 and "Traceback" not in str(ours[1]), ours
    if case != "bw-setup-region":   # a token prompt shows none of what was typed
        assert "0.half" not in str(ours[1]), ours[1]
