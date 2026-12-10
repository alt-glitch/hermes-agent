"""The argv scan (`hermes.cli.argv.scan`).

SCAN-TOTAL: any argv scans without raising.

PP-04 (profile-name grammar applied differently at each gate): `-p NAME`, `-p` with any spelling
of NAME, and `--profile=NAME` reach the same decision, reject or the same canonical name, the one
`ProfileId.parse` makes; and where `-p NAME` sits among the other arguments (anywhere before `--`,
outside `mcp add --args`) never changes the profile selected or what argparse is left to parse.
"""

from __future__ import annotations

from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes.cli.argv import scan
from hermes.core.home import InvalidProfileName, ProfileId

ROOT_UNITS = [["--yolo"], ["-m", "gpt-x"], ["--model=gpt-x"], ["-w"], ["--in", "some dir"], ["-t", "web,files"],
              ["--provider", "p"], ["-s", "a,b"], ["--safe-mode"], ["--mod", "abbrev"]]
COMMANDS = [["config", "path"], ["status"], ["config", "get", "model"], ["sessions", "list", "--limit", "3"],
            ["gateway", "run"], ["mcp", "add", "srv", "--url", "http://x"], ["chat", "-q", "hello there"],
            ["skills", "list"], ["profile", "list"]]


def units_of(command: list[str]) -> list[list[str]]:
    """A command's words as units no `-p` may split: an option and its value stay together."""
    units, i = [], 0
    while i < len(command):
        takes = command[i].startswith("--") and i + 1 < len(command) and not command[i + 1].startswith("-")
        units.append(command[i:i + 2] if takes else command[i:i + 1])
        i += 2 if takes else 1
    return units


def canonical(raw: str) -> str | None:
    try:
        return ProfileId.parse(raw).name
    except InvalidProfileName:
        return None


@given(st.lists(st.one_of(st.text(), st.sampled_from(["-p", "--profile", "--", "-", "-h", "--profile=", "mcp",
                                                       "add", "--args", "-pwork", "-c", "--version"]))))
@settings(max_examples=500, deadline=None)
def test_scan_is_total(argv: list[str]) -> None:
    """SCAN-TOTAL."""
    invocation = scan(argv)
    assert invocation.argv == tuple(argv)


@given(roots=st.lists(st.sampled_from(ROOT_UNITS), max_size=3), command=st.sampled_from(COMMANDS),
       name=st.sampled_from(["work", "ops-2", "q_1", "default", "x" * 64]), where=st.integers(0, 20),
       flag=st.sampled_from(["-p", "--profile", "--profile="]))
@settings(max_examples=400, deadline=None)
def test_profile_placement_never_changes_the_profile(roots, command, name, where, flag) -> None:
    """PP-04: `-p` anywhere before the end selects the same profile and leaves the same argv."""
    units = [u for root in roots for u in [root]] + units_of(command)
    at = where % (len(units) + 1)
    profile_unit = [f"--profile={name}"] if flag == "--profile=" else [flag, name]
    argv = [w for u in units[:at] for w in u] + profile_unit + [w for u in units[at:] for w in u]
    invocation = scan(argv)
    assert invocation.profile == name
    assert invocation.profile_refused is None
    assert list(invocation.rest) == [w for u in units for w in u]
    assert invocation.command_path == (command[0],)


@given(spelled=st.one_of(st.text(max_size=70), st.sampled_from(["WORK", " work ", "work\n", "﻿work", "Default",
                                                                  "x" * 65, "../work", "a/b", ""])))
@settings(max_examples=500, deadline=None)
@example(spelled="WOR\u212a")  # Kelvin sign: `main`'s `-p` casefolded it to `work`; the kernel rejects it
@example(spelled="Bad!")       # `main` refused `-p Bad!` with exit 2 but took `--profile=Bad!` to exit 1
def test_every_spelling_gate_decides_alike(spelled: str) -> None:
    """PP-04: `-p X`, `--profile X` and `--profile=X` before the command make the decision
    `ProfileId.parse` makes: the same canonical name, or a refusal."""
    want = canonical(spelled)
    decisions = []
    for argv in (["-p", spelled, "status"], ["--profile", spelled, "status"], [f"--profile={spelled}", "status"]):
        invocation = scan(argv)
        decisions.append((invocation.profile, invocation.profile_refused is not None))
    looks_like_an_option = spelled.startswith("-") or ":" in spelled
    if want is not None:
        assert decisions == [(want, False)] * 3
    elif looks_like_an_option:  # another tool's `-p no:xdist`: left in argv for argparse to report
        assert decisions[2] == (None, True)
        assert all(profile is None for profile, _ in decisions)
    else:
        assert decisions == [(None, True)] * 3


@given(name=st.sampled_from(["work", "ops"]), tail=st.lists(st.sampled_from(["x", "-v", "--flag"]), max_size=3))
def test_profile_after_double_dash_or_mcp_args_is_not_hermes(name: str, tail: list[str]) -> None:
    """PP-04: argv after `--`, or after `mcp add ... --args`, belongs to another program."""
    for argv in (["chat", "--", *tail, "-p", name], ["mcp", "add", "srv", "--args", *tail, "--profile", name]):
        invocation = scan(argv)
        assert invocation.profile is None and invocation.profile_refused is None
        assert list(invocation.rest) == argv
