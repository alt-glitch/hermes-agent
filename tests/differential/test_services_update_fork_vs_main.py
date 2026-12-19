"""A fork's checkout and the official repository, against `main` (`_sync_with_upstream_if_needed`, then
`_push_synced_fork` once the update is validated): the same screen, the same commit checked out, the same
commit on the fork's `main`, the same remotes, the same decline marker, and the same answer to "was the
official repository checked" (`main`'s return value; the rewrite's completion line reads it).

Both sides start from one fixture copied twice (so every commit id is the same): a bare `up.git` standing for
the official repository (the real URL is redirected to it with git's `insteadOf`), a bare `fork.git` (origin),
and a clone of the fork at origin's `main`, which is where `main` runs its sync: after the origin pull.
"""

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from main_tree import environment, launcher, requires_main

from hermes.services.update import Tree, check, fork
from hermes.services.update.target import Relation, resolve

pytestmark = requires_main

_MAIN = """
import pathlib, sys
from hermes_cli import update_cmd_git as g
answer = sys.argv[2]
ask = None if answer == "-" else (lambda _question, _default: answer)
checked = g._sync_with_upstream_if_needed(["git"], pathlib.Path(sys.argv[1]), assume_yes=answer == "-",
                                          input_fn=ask)
g._push_synced_fork(["git"], pathlib.Path(sys.argv[1]))
print(f"checked={checked}")
"""

# What git itself prints during `main`'s fast-forward (its merge runs uncaptured); the rewrite's move says its own
# lines in the update, after the sync.
_GIT_MERGE_OUTPUT = ("Updating ", "Fast-forward", " create mode ", "  ✓ Updated from upstream")
_DIFFSTAT = re.compile(r" \d+ files? changed")


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd, check=True,
                          capture_output=True, text=True).stdout.strip()


def _commit(work: Path, name: str, remote: str) -> None:
    (work / name).write_text(name)
    _git(work, "add", name)
    _git(work, "commit", "-qm", name)
    _git(work, "push", "-q", remote, "HEAD:main")


# Each case: how the fixture differs from "the fork trails upstream by one commit, no upstream remote yet",
# and what the person answers ("-": nobody can: `--yes` on main's side, no terminal on ours).
_CASES: dict[str, tuple[str, str]] = {
    "behind, accepted": ("", "y"),
    "behind, accepted by Enter": ("", ""),
    "behind, remote already there": ("remote", "-"),
    "declined": ("", "n"),
    "nobody to ask": ("", "-"),
    "declined before": ("marker", "y"),
    "fork has its own commits": ("fork-ahead remote", "-"),
    "fork up to date": ("even remote", "-"),
    "upstream unreachable": ("broken-remote", "-"),
    "push refused": ("remote refuse-push", "-"),
    "a local branch shadows upstream/main": ("remote shadow", "-"),
}


def _fixture(root: Path, shape: str) -> None:
    up, origin, work = root / "up.git", root / "fork.git", root / "work"
    root.mkdir()
    _git(root, "init", "-q", "--bare", "-b", "main", str(up))
    _git(root, "init", "-q", "--bare", "-b", "main", str(origin))
    _git(root, "init", "-q", "-b", "main", str(work))
    _git(work, "remote", "add", "up", str(up))
    _git(work, "remote", "add", "fork", str(origin))
    _commit(work, "first", "up")
    _git(work, "push", "-q", "fork", "HEAD:main")
    if "even" not in shape:
        _commit(work, "upstream-1", "up")
        if "shadow" in shape:
            _commit(work, "upstream-2", "up")
    if "fork-ahead" in shape:
        _git(work, "checkout", "-q", "HEAD~1")
        _commit(work, "fork-own", "fork")
    _git(root, "clone", "-q", "fork.git", "co")
    checkout = root / "co"
    _git(checkout, "remote", "set-url", "origin", "../fork.git")  # relative: each copy pushes to its own
    if "remote" in shape:
        _git(checkout, "remote", "add", "upstream", fork.OFFICIAL_URL)
    if "broken-remote" in shape:
        _git(checkout, "remote", "set-url", "upstream", "../nowhere.git")
    if "shadow" in shape:  # a local branch named like the remote-tracking ref, at an older commit
        _git(checkout, "fetch", "-q", "upstream", "+refs/heads/main:refs/remotes/upstream/main")
        _git(checkout, "branch", "upstream/main", "refs/remotes/upstream/main~2")
    if "refuse-push" in shape:
        hook = origin / "hooks" / "pre-receive"
        hook.write_text("#!/bin/sh\necho 'refused by the test' >&2\nexit 1\n")
        hook.chmod(0o755)
    (root / "home").mkdir()
    if "marker" in shape:
        (root / "home" / fork.SKIP_PROMPT).touch()


def _redirect(root: Path) -> dict[str, str]:
    """git reads the official URL as the fixture's `up.git` (both sides, and only through this environment)."""
    return {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": f"url.{root / 'up.git'}.insteadOf",
            "GIT_CONFIG_VALUE_0": fork.OFFICIAL_URL, "GIT_TERMINAL_PROMPT": "0"}


def _state(root: Path) -> dict[str, object]:
    checkout = root / "co"
    # as configured (`git remote -v` would show the URL rewritten by this process's `insteadOf`)
    remotes = subprocess.run(["git", "config", "--get-regexp", r"^remote\..*\.url$"], cwd=checkout,
                             capture_output=True, text=True, check=True)
    return {
        "head": _git(checkout, "log", "-1", "--format=%s"),
        "fork main": _git(root / "fork.git", "log", "-1", "--format=%s", "main"),
        "remotes": sorted(remotes.stdout.splitlines()),
        "marker": (root / "home" / fork.SKIP_PROMPT).exists(),
    }


def _screen(text: str, root: Path) -> list[str]:
    lines = text.replace(str(root), "<root>").splitlines()
    return [line for line in lines
            if not line.startswith(_GIT_MERGE_OUTPUT) and " | " not in line and not _DIFFSTAT.match(line)]


@pytest.mark.parametrize("case", _CASES)
def test_a_forks_sync_with_upstream_is_mains(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str) -> None:
    shape, answer = _CASES[case]
    _fixture(tmp_path / "fixture", shape)
    theirs, ours = tmp_path / "main", tmp_path / "ours"
    shutil.copytree(tmp_path / "fixture", theirs, symlinks=True)
    shutil.copytree(tmp_path / "fixture", ours, symlinks=True)

    env = environment() | _redirect(theirs) | {
        "BENCH_HOME": str(theirs / "home"), "BENCH_CWD": str(theirs), "HOME": str(theirs),
        "HERMES_HOME": str(theirs / "home"), "LC_ALL": "C.UTF-8", "NO_COLOR": "1", "TZ": "UTC"}
    done = subprocess.run([str(launcher()), "python", "-c", _MAIN, str(theirs / "co"), answer], env=env,
                          capture_output=True, text=True, timeout=300, check=False, stdin=subprocess.DEVNULL)
    assert done.returncode == 0, done.stderr
    *their_screen, their_checked = done.stdout.rstrip("\n").splitlines()

    for key, value in _redirect(ours).items():
        monkeypatch.setenv(key, value)
    tree, lines = Tree(ours / "co"), []
    synced = fork.sync(tree, resolve(tree, "main", "main"), ours / "home", None if answer == "-" else lambda _q: answer,
                       lines.append)
    if synced.target.relation is Relation.BEHIND:  # the update's move, install and verify, then the push
        assert tree.git("merge", "--ff-only", "--quiet", synced.target.sha).returncode == 0
        fork.publish(tree, synced, lines.append)

    assert lines == _screen("\n".join(their_screen), theirs)
    assert f"checked={synced.checked}" == their_checked
    assert _state(ours) == _state(theirs)
    assert os.environ["GIT_CONFIG_COUNT"] == "1"


_MAIN_CHECK = """
import pathlib, sys
from hermes_cli import update_cmd_check as check
root = pathlib.Path(sys.argv[1])
print("→ Update channel: main")  # channel_compare_branch's first line, before it hands over the branch
fetched, compare = check.fetch_compare_branch(["git"], root, "main", [])
if fetched.returncode == 0:
    check.report_rev_list_verdict(["git"], root, compare)
"""

# `hermes update --check` on `main`: the fork's checkout compares with upstream's `main` when it follows it.
_CHECK_CASES = {
    "upstream ahead": "remote",
    "upstream even": "even remote",
    "no upstream remote": "",
    "upstream unreachable: origin instead": "broken-remote",
}


@pytest.mark.parametrize("case", _CHECK_CASES)
def test_check_compares_a_fork_with_upstream_as_main_does(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                           case: str) -> None:
    _fixture(tmp_path / "fixture", _CHECK_CASES[case])
    theirs, ours = tmp_path / "main", tmp_path / "ours"
    shutil.copytree(tmp_path / "fixture", theirs, symlinks=True)
    shutil.copytree(tmp_path / "fixture", ours, symlinks=True)
    env = environment() | _redirect(theirs) | {
        "BENCH_HOME": str(theirs / "home"), "BENCH_CWD": str(theirs), "HOME": str(theirs),
        "HERMES_HOME": str(theirs / "home"), "LC_ALL": "C.UTF-8", "NO_COLOR": "1", "TZ": "UTC"}
    done = subprocess.run([str(launcher()), "python", "-c", _MAIN_CHECK, str(theirs / "co")], env=env,
                          capture_output=True, text=True, timeout=300, check=False, stdin=subprocess.DEVNULL)
    assert done.returncode == 0, done.stderr

    for key, value in _redirect(ours).items():
        monkeypatch.setenv(key, value)
    lines: list[str] = []
    assert check(Tree(ours / "co"), "main", "main", "0.0.0", lines.append, as_json=False) == 0
    assert lines == done.stdout.splitlines()
