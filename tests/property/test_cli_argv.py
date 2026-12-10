"""The `hermes` argv scan (ARGV-TOTAL, PP-04 at the `-p` gate).

ARGV-TOTAL: `argv.scan` never raises, and it picks the profile exactly as the old entry's pre-scan
(`hermes_cli._parser.scan_profile_flag`, run in a child process so this process imports no old
module) and the top-level command exactly as argparse routes it (built from the table, which
renders all 443 golden help pages, so it is the old parser's shape).

PP-04 (profile-name grammar applied differently at each gate), at the CLI gate: wherever `-p NAME`,
`--profile NAME` or `--profile=NAME` sits before the command word, the run makes one decision:
the same canonical profile, or a refusal. A valid name selects the same profile anywhere before
`--`, and argparse sees the same argv without it.
"""

from __future__ import annotations

import contextlib
import io
import json
import subprocess
import sys
from pathlib import Path

from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes_agent.cli import argv as argv_scan
from hermes_agent.cli import parser
from hermes_core.home import InvalidProfileName, ProfileId

REPO = Path(__file__).resolve().parents[2]
ROOT_FLAGS = ["--version", "-V", "-z", "--oneshot", "--usage-file", "-m", "--model", "--provider", "--reasoning",
              "-t", "--toolsets", "--resume", "-r", "--in", "--continue", "-c", "-w", "--worktree", "--yolo",
              "-s", "--skills", "--tui", "--cli", "--safe-mode", "--mod", "--prov", "--yo", "--model=x", "-mfoo",
              "-wz", "-ws", "--ignore-user-config", "--ign", "-h", "--help", "--he", "-wh"]
WORDS = ["config", "path", "show", "profile", "list", "chat", "gateway", "status", "gui", "desktop", "memory-graph",
         "mcp", "add", "--args", "x", "gpt-4", "hello world", "-5", "-", "", "--", "Work", "work", "bad!", "no:xdist",
         " spaced ", "--bogus", "-q", "ß", "default", "a" * 65]
tokens = st.one_of(st.sampled_from(ROOT_FLAGS + WORDS + ["-p", "--profile", "--profile=Work", "--profile=bad!"]),
                   st.text(st.characters(codec="utf-8", exclude_categories=("Cs",)), max_size=8))
argvs = st.lists(tokens, max_size=8)

OLD_SCAN = """
import json, sys
import hermes_cli._parser as old
old._looks_like_hermes_invocation = lambda: True
out = []
for argv in json.load(sys.stdin):
    try:
        out.append(list(old.scan_profile_flag(list(argv))) + [False])
    except SystemExit:
        out.append([None, 0, None, True])
json.dump(out, sys.stdout)
"""


def old_scans(batch: list[list[str]]) -> list[list]:
    proc = subprocess.run([sys.executable, "-c", OLD_SCAN], input=json.dumps(batch), capture_output=True,
                          text=True, cwd=REPO, timeout=120, check=True)
    return json.loads(proc.stdout)


@given(st.lists(argvs, min_size=1, max_size=40))
@settings(max_examples=25, deadline=None)
@example([["-p", "Work", "config", "path"], ["config", "-p", "bad!"], ["-p", "bad!", "config"],
          ["--profile=Bad!"], ["mcp", "add", "x", "--args", "-p", "work"], ["-m", "-p", "work"],
          ["-c", "-p", "work"], ["-c", "x", "-p", "work"], ["-p", "no:xdist"], ["--", "-p", "work"]])
def test_profile_choice_matches_the_old_prescan(batch):
    for argv, (profile, consumed, index, refused) in zip(batch, old_scans(batch), strict=True):
        arity = argv_scan._root_arity()
        assert argv_scan.scan_profile(list(argv), arity) == (profile, consumed, index, refused), argv
        invocation = argv_scan.scan(argv)
        assert (invocation.profile, invocation.profile_refused) == (profile, refused), argv


def argparse_command(rest: list[str]) -> tuple[str, ...] | None:
    """The top-level command argparse routes *rest* to, or None when argparse would not parse it."""
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            _, path = parser.parse(rest, lambda: {"home": "~/.hermes", "home_path": "/h/.hermes"})
    except (parser.Handoff, parser.Finished):
        return None
    return path[:1]


@given(argvs)
@settings(max_examples=400, deadline=None)
@example(["--prov", "x", "config", "path"])
@example(["--mod", "x", "config", "path"])
@example(["--model=x", "config", "path"])
@example(["-wz", "config", "path"])
@example(["-mfoo", "config", "path"])
@example(["--", "config", "path"])
@example(["-5"])
@example(["gui"])
def test_scan_is_total_and_finds_argparses_command(argv):
    invocation = argv_scan.scan(argv)
    command = argparse_command(list(invocation.rest))
    if command is not None:
        assert invocation.command_path == command, (argv, invocation)


def decision(argv: list[str]) -> str | None:
    """The profile the run serves (canonical id), None for none named, or "REFUSED"."""
    invocation = argv_scan.scan(argv)
    if invocation.profile_refused:
        return "REFUSED"
    if invocation.profile is None:
        before = invocation.rest[:invocation.rest.index(invocation.command_word)] if invocation.command_word \
            in invocation.rest else invocation.rest
        return "REFUSED" if {"-p", "--profile"} & set(before) else None  # argparse rejects a stray -p
    try:
        return ProfileId.parse(invocation.profile).name
    except InvalidProfileName:
        return "REFUSED"


names = st.one_of(st.sampled_from(["work", "Work", " work ", "WORK\n", "a" * 64, "a" * 65, "bad!", "../x", "default",
                                   "Default", "ß", "x:y", "-flag", "﻿work", "w_rk-2"]),
                  st.text(st.characters(codec="utf-8", exclude_categories=("Cs",)), min_size=1, max_size=10))
spellings = st.sampled_from(["-p", "--profile", "--profile="])
bases = st.sampled_from([["config", "path"], ["--yolo", "config", "path"], ["-m", "gpt", "status"], ["--tui"],
                         ["-w", "chat", "-q", "hi"], ["gateway", "run"], []])


def insert(base: list[str], at: int, spelling: str, name: str) -> list[str]:
    flag = [f"--profile={name}"] if spelling == "--profile=" else [spelling, name]
    return base[:at] + flag + base[at:]


def slots(base: list[str], *, before_command: bool) -> list[int]:
    """Token boundaries that are not a root option's value slot (`-m VALUE`), optionally only those
    before the command word."""
    command = argv_scan.scan(base).command_word
    end = base.index(command) if before_command and command in base else len(base)
    return [i for i in range(end + 1) if i == 0 or base[i - 1] != "-m"]


@given(names, bases)
@settings(max_examples=300, deadline=None)
@example("Bad!", ["config", "path"])
@example("x:y", ["config", "path"])
@example("WORK\n", ["--yolo", "config", "path"])
def test_profile_flag_placement_makes_one_decision(name, base):
    """PP-04: every spelling and placement of the flag before the command word decides alike."""
    decisions = {(spelling, at): decision(insert(base, at, spelling, name))
                 for spelling in ("-p", "--profile", "--profile=") for at in slots(base, before_command=True)}
    assert len(set(decisions.values())) == 1, decisions


@given(st.sampled_from(["work", "Work", " WORK ", "w_rk-2", "a" * 64]), bases, spellings, st.data())
@settings(max_examples=200, deadline=None)
def test_valid_profile_selected_anywhere_before_dashdash(name, base, spelling, data):
    argv = insert(base, data.draw(st.sampled_from(slots(base, before_command=False))), spelling, name)
    invocation = argv_scan.scan(argv)
    assert invocation.profile == name.strip().casefold(), argv
    assert list(invocation.rest) == base, argv
