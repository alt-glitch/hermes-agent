"""PM-04: an update never destroys or strands the user's own work in the checkout.

For any overlay of user work on a real git checkout (tracked files edited, staged, staged then edited,
deleted; untracked and ignored files, one of them at a path the update adds; a local commit) and any
target (files changed, deleted, added; an install that works or fails), after `hermes update` every
byte the user wrote is in the working tree, the index, a stash entry or a commit some ref reaches. A run
that leaves anything parked never reports success.

The checkout's `pm` is a stand-in that writes a launcher (as in `tests/integration/test_services_update_run.py`).
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from hermes.services.update import Run, Tree, update

_PM = """
import pathlib
def main(argv):
    root = pathlib.Path(__file__).resolve().parents[2]
    if (root / "MODE").read_text().strip() == "fail":
        print("error: the environment could not be built")
        return 1
    launcher = root / ".hermes" / "bin" / "hermes"
    launcher.parent.mkdir(parents=True, exist_ok=True)
    launcher.write_text("#!/bin/sh\\n# pm.environments.boot\\nexit 0\\n")
    launcher.chmod(0o755)
    return 0
"""
FILES = ("a.txt", "b.txt", "c.txt")
TRACKED = st.sampled_from(["keep", "edit", "stage", "stage-then-edit", "delete"])
UPSTREAM = st.sampled_from(["keep", "edit", "delete"])


def _git(cwd: Path, *args: str, check: bool = True) -> str:
    done = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "core.hooksPath=", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=check,
    )
    return done.stdout


def _write(path: Path, text: str) -> bytes:
    path.write_text(text)
    return text.encode()


def _recoverable(root: Path) -> set[bytes]:
    """Every blob in the working tree, the index, any stash entry (its index and tree), or reachable from a ref."""
    found = {p.read_bytes() for p in root.rglob("*") if p.is_file() and ".git" not in p.parts}
    stashes = _git(root, "reflog", "--format=%H", "refs/stash", check=False).split()
    objects = _git(root, "rev-list", "--objects", "--all", *stashes).split("\n")
    shas = [line.split(" ")[0] for line in objects if line]
    shas += [line.split()[1] for line in _git(root, "ls-files", "--stage").splitlines()]  # the index
    batch = subprocess.run(
        ["git", "cat-file", "--batch-check=%(objectname) %(objecttype)"],
        cwd=root,
        input="\n".join(shas),
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    for line in batch.splitlines():
        sha, kind = line.split()
        if kind == "blob":
            found.add(
                subprocess.run(["git", "cat-file", "blob", sha], cwd=root, capture_output=True, check=True).stdout
            )
    return found


def _scenario(
    base: Path,
    upstream: list[str],
    adds: bool,
    user: list[str],
    untracked_collides: bool,
    ignored: bool,
    local_commit: bool,
    install_fails: bool,
) -> tuple[Tree, list[bytes], Path]:
    origin, work, checkout = base / "origin.git", base / "work", base / "home" / "hermes-agent"
    _git(base, "init", "-q", "--bare", "-b", "main", str(origin))
    _git(base, "clone", "-q", str(origin), str(work))
    (work / "src" / "pm").mkdir(parents=True)
    (work / "src" / "pm" / "__init__.py").write_text("")
    (work / "src" / "pm" / "cli.py").write_text(_PM)
    (work / ".gitignore").write_text("/.hermes/\n__pycache__/\n*.log\n")
    (work / "MODE").write_text("ok\n")
    for name in FILES:
        (work / name).write_text(f"base {name}\n")
    _git(work, "add", "-A")
    _git(work, "commit", "-qm", "base")
    _git(work, "push", "-q", "origin", "HEAD:main")
    _git(base, "clone", "-q", str(origin), str(checkout))
    assert Tree(checkout).install(sys.executable, {"PATH": "/usr/bin:/bin"}, lambda _: None).ok
    for name, change in zip(FILES, upstream, strict=True):
        if change == "edit":
            (work / name).write_text(f"upstream {name}\n")
        elif change == "delete":
            (work / name).unlink()
    if adds:
        (work / "new.txt").write_text("upstream new\n")
    (work / "MODE").write_text("fail\n" if install_fails else "ok\n")
    _git(work, "add", "-A")
    _git(work, "commit", "-q", "--allow-empty", "-m", "target")
    _git(work, "push", "-q", "origin", "HEAD:main")
    mine: list[bytes] = []
    if local_commit:
        mine.append(_write(checkout / "mine.txt", "committed by me\n"))
        _git(checkout, "add", "mine.txt")
        _git(checkout, "commit", "-qm", "mine")
    for name, change in zip(FILES, user, strict=True):
        path = checkout / name
        if change == "edit":
            mine.append(_write(path, f"my {name}\n"))
        elif change == "stage":
            mine.append(_write(path, f"my staged {name}\n"))
            _git(checkout, "add", name)
        elif change == "stage-then-edit":
            mine.append(_write(path, f"my staged {name}\n"))
            _git(checkout, "add", name)
            mine.append(_write(path, f"my later {name}\n"))
        elif change == "delete":
            path.unlink()
    if untracked_collides:
        mine.append(_write(checkout / "new.txt", "my untracked new\n"))
    mine.append(_write(checkout / "notes.txt", "my untracked notes\n"))
    if ignored:
        mine.append(_write(checkout / "debug.log", "my ignored log\n"))
    return Tree(checkout), mine, base / "home"


@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(
    upstream=st.lists(UPSTREAM, min_size=3, max_size=3),
    adds=st.booleans(),
    user=st.lists(TRACKED, min_size=3, max_size=3),
    untracked_collides=st.booleans(),
    ignored=st.booleans(),
    local_commit=st.booleans(),
    install_fails=st.booleans(),
)
# The conflict that once ended "Update complete!" with the user's edit parked (main 52d814cfd0).
@example(
    upstream=["edit", "keep", "keep"],
    adds=False,
    user=["edit", "keep", "keep"],
    untracked_collides=False,
    ignored=False,
    local_commit=False,
    install_fails=False,
)
# Staged, then edited again: both versions are the user's.
@example(
    upstream=["keep", "edit", "keep"],
    adds=True,
    user=["stage-then-edit", "keep", "keep"],
    untracked_collides=True,
    ignored=True,
    local_commit=False,
    install_fails=True,
)
def test_every_user_byte_survives(
    upstream: list[str],
    adds: bool,
    user: list[str],
    untracked_collides: bool,
    ignored: bool,
    local_commit: bool,
    install_fails: bool,
) -> None:
    with tempfile.TemporaryDirectory() as raw:
        tree, mine, home = _scenario(
            Path(raw), upstream, adds, user, untracked_collides, ignored, local_commit, install_fails
        )
        lines: list[str] = []
        run = Run(
            tree=tree,
            home=home,
            root=home,
            channel="main",
            branch="main",
            origin="o",
            official=False,
            keep_stash=False,
            restart_gateway=False,
            python=sys.executable,
            environ={"PATH": "/usr/bin:/bin"},
            label=lambda: tree.short(),
            argv=(),
        )
        code = update(run, lines.append)
        recoverable = _recoverable(tree.root)
        lost = [blob for blob in mine if blob not in recoverable]
        assert lost == [], (lost, "\n".join(lines))
        parked = _git(tree.root, "stash", "list").strip()
        if parked:
            assert code != 0, lines  # something is owed to the user: never a success
        if code == 0:
            assert any("Update complete" in line or "Up to date" in line for line in lines), lines
