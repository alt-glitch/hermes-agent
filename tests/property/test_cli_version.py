"""The install stamp never outlives the checkout it describes (INSTALL-STAMP-STALE).

INSTALL-STAMP-STALE: `hermes --version` reads a git checkout's revision facts from a stamp keyed
by cheap file facts instead of running git. For any sequence of commits, branch switches,
detaches, fetches of a moved origin, tags, `pack-refs`, origin URL changes, staged edits and
resets, the facts a warm process reads (the stamp written by the previous run) equal the facts
git reports now. A key that misses one input (the origin ref, packed-refs, the index) serves the
previous answer; `test_a_key_blind_to_packed_and_remote_refs_is_caught` shows such a variant
failing this property.
"""

import os
import shutil
import subprocess
import tempfile
from collections.abc import Callable
from pathlib import Path

import pytest
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from hermes.core.home import Home
from hermes.services import install

ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "t",
       "GIT_COMMITTER_EMAIL": "t@example.com", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, env=ENV, capture_output=True, text=True, check=True).stdout.strip()


def _upstream(world: Path, co: Path) -> None:
    """The origin's main moves one commit, then the checkout fetches it."""
    origin = world / "origin.git"
    parent = git(origin, "rev-parse", "main")
    git(origin, "update-ref", "refs/heads/main", git(origin, "commit-tree", f"{parent}^{{tree}}", "-p", parent, "-m", "u"))
    git(co, "fetch", "-q")


def _stage(world: Path, co: Path) -> None:
    (co / "file.txt").write_text(f"{os.urandom(4).hex()}\n")
    git(co, "add", "file.txt")


OPS: dict[str, Callable[[Path, Path], object]] = {
    "commit": lambda w, co: git(co, "commit", "-q", "--allow-empty", "-m", "c"),
    "branch": lambda w, co: git(co, "checkout", "-q", "-B", f"b{len(list((co / '.git/refs/heads').iterdir()))}"),
    "main": lambda w, co: git(co, "checkout", "-q", "main"),
    "detach": lambda w, co: git(co, "checkout", "-q", "--detach"),
    "upstream": _upstream,
    "tag": lambda w, co: git(co, "tag", "-f", f"v0.{len(git(co, 'tag').split())}.0"),
    "pack": lambda w, co: git(co, "pack-refs", "--all"),
    "official": lambda w, co: git(co, "remote", "set-url", "origin", "https://github.com/NousResearch/hermes-agent.git"),
    "local-origin": lambda w, co: git(co, "remote", "set-url", "origin", str(w / "origin.git")),
    "stage": _stage,
    "reset": lambda w, co: git(co, "reset", "-q", "--hard", "origin/main"),
}


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """An origin with two commits and a checkout of it, copied fresh for every example."""
    world = tmp_path_factory.mktemp("stamp")
    seed = world / "seed"
    seed.mkdir()
    git(seed, "init", "-q", "-b", "main")
    (seed / "file.txt").write_text("one\n")
    git(seed, "add", "file.txt")
    git(seed, "commit", "-q", "-m", "one")
    git(seed, "commit", "-q", "--allow-empty", "-m", "two")
    git(world, "clone", "-q", "--bare", str(seed), "origin.git")
    git(world, "clone", "-q", str(world / "origin.git"), "co")
    (world / "home").mkdir()
    return world


def check(template: Path, ops: list[str]) -> None:
    world = Path(tempfile.mkdtemp(dir=template.parent))
    try:
        shutil.copytree(template, world, dirs_exist_ok=True, symlinks=True)
        co, home = world / "co", Home.at(world / "home")
        # The home holds this install (PM and the installers make its folder): only then is the stamp kept.
        (world / "home" / "installs" / install.install_id(str(co))).mkdir(parents=True)
        git(co, "remote", "set-url", "origin", str(world / "origin.git"))
        for op in ["start", *ops]:
            if op != "start":
                OPS[op](world, co)
            facts, stamp = install.read(str(co), home, {})
            stamp.save()  # what the previous `hermes --version` left for this one
            assert facts.checkout == install.compute_checkout(str(co))[0], f"stale after {op}"
    finally:
        shutil.rmtree(world, ignore_errors=True)


@settings(max_examples=12, deadline=None, derandomize=True, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(ops=st.lists(st.sampled_from(sorted(OPS)), min_size=1, max_size=4))
@example(ops=["upstream"])  # a fetch moves only refs/remotes/origin/main
@example(ops=["pack", "upstream"])  # ... and with refs packed, only the loose ref appears
@example(ops=["stage"])  # the index decides `.dirty`
@example(ops=["pack", "tag"])
def test_stamp_follows_the_checkout(template: Path, ops: list[str]) -> None:
    check(template, ops)


def test_a_key_blind_to_packed_and_remote_refs_is_caught(template: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The broken variant: a key of HEAD and the ref it names only. A fetch then leaves the
    stamp's upstream behind, and the property above finds it."""
    real = install.facts_key
    monkeypatch.setattr(install, "facts_key", lambda repo: real(repo)[:5])
    with pytest.raises(AssertionError, match="stale after upstream"):
        check(template, ["upstream"])
