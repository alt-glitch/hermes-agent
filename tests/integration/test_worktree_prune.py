"""Safety and failure recovery on real local checkouts, without a network remote."""

import json
import os
import sqlite3
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

import pytest

from hermes.core.config.views import WorktreesSection
from hermes.core.home import Home
from hermes.services import worktrees
from hermes.services.worktrees import snapshot
from hermes.services.worktrees.git import Checkout, Git
from hermes.services.worktrees.prune import Reclaimed


@dataclass
class Project:
    git: Git
    home: Home

    def add(self, name: str) -> Path:
        path = self.git.path / ".worktrees" / name
        self.git.run("worktree", "add", "-b", name, str(path))
        return path

    def reclaim(self, *, dry_run: bool = False, days: float | None = None, **options: object) -> Reclaimed:
        return worktrees.prune(self.git, self.home, WorktreesSection.parse(options), days,
                               dry_run=dry_run, trees_only=False, branches_only=False)


@pytest.fixture()
def project(tmp_path: Path) -> Project:
    env = {"HOME": str(tmp_path), "PATH": os.environ["PATH"], "GIT_CONFIG_NOSYSTEM": "1"}
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-b", "main"], env=env, cwd=repo, check=True, capture_output=True)
    (repo / "file").write_text("original")
    (repo / ".gitignore").write_text("ignored\n")
    git = Git.repository(env, str(repo))
    git.run("add", "file", ".gitignore")
    git.run("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-m", "seed")
    home = Home.at(tmp_path / "profile")
    home.mkdir()
    return Project(git, home)


def _idle(git: Git, path: Path) -> None:
    admin = Path(git.at(path).text("rev-parse", "--absolute-git-dir"))
    past = time.time() - 90 * 3600
    for item in (*path.rglob("*"), path, admin / "HEAD", admin / "logs/HEAD"):
        os.utime(item, (past, past), follow_symlinks=False)


def test_keeps_pins_across_profiles_kanban_and_open_files(project: Project) -> None:
    active, child, live, clean = (project.add(name) for name in ("active", "child", "live", "clean"))
    other = project.home.root / "profiles/second"
    other.mkdir(parents=True)
    db = other / "state.db"
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE resumable_subagents(state TEXT, record_json TEXT, expires_at REAL)")
        conn.execute("INSERT INTO resumable_subagents VALUES ('resumable', ?, NULL)",
                     (json.dumps({"pin_paths": [str(child / "subdirectory")]}),))
    before = db.read_bytes()
    with sqlite3.connect(project.home.path / "kanban.db") as conn:
        conn.execute("CREATE TABLE tasks(status TEXT, workspace_path TEXT)")
        conn.execute("INSERT INTO tasks VALUES ('running', ?)", (str(active / "subdirectory"),))
    with (live / "file").open("rb"):
        result = project.reclaim()
    assert {step.name: step.action for step in result.sweep} == {
        "child": "skip-resumable", "active": "skip-kanban", "live": "skip-live-process", "clean": "skip-young"}
    assert all((p / "file").exists() for p in (active, child, live))
    assert not clean.exists()
    assert db.read_bytes() == before


def test_hidden_work_embedded_repos_ignored_locks_and_unregistered_dirs_stay(project: Project) -> None:
    ignored, hidden, locked, nested, private, task = (
        project.add(name) for name in ("ignored-file", "hidden", "locked", "nested", "private", "t_abc"))
    (ignored / "ignored").write_bytes(b"private")
    project.git.at(hidden).run("update-index", "--assume-unchanged", "file")
    (hidden / "file").write_text("unreported")
    project.git.run("worktree", "lock", str(locked))
    project.git.at(nested).run("init", "sub")
    project.git.at(private).run("update-ref", "refs/worktree/important", "HEAD")
    unknown = task.parent / "unknown"
    unknown.mkdir()
    link = task.parent / "link"
    link.symlink_to(unknown)
    result = project.reclaim()
    assert not result.actions
    assert (hidden / "file").read_text() == "unreported"
    assert (ignored / "ignored").read_bytes() == b"private"
    assert all(p.is_dir() for p in (locked, nested, private, task, unknown, link))


def test_retention_only_restricts_age_and_size_and_never_changes_an_index_in_preview(project: Project) -> None:
    lane = project.add("topic")
    (lane / "other").write_bytes(b"x" * (1024 * 1024 + 1))
    (lane / "file").write_text("changed")
    _idle(project.git, lane)
    index = Path(project.git.at(lane).text("rev-parse", "--absolute-git-dir")) / "index"
    old = index.read_bytes()
    assert project.reclaim(days=8).sweep[0].action == "skip-young"
    assert project.reclaim(archive_dirty=False).sweep[0].action == "keep-dirty"
    assert project.reclaim(archive_max_file_mb=1).sweep[0].action == "keep-large-untracked"
    assert project.reclaim(dry_run=True).sweep[0].action == "archive-remove"
    assert index.read_bytes() == old
    assert not project.git.refs("refs/hermes/archive/")
    (lane / "file").write_text("still working")
    assert not project.reclaim().actions
    assert (lane / "file").read_text() == "still working"


@pytest.mark.parametrize("race", ["work", "stage", "lock", "failure"])
def test_archive_failure_or_concurrent_activity_keeps_the_checkout(
    project: Project, monkeypatch: pytest.MonkeyPatch, race: str
) -> None:
    lane = project.add("topic")
    (lane / "file").write_text("old")
    _idle(project.git, lane)
    save = snapshot.save

    def change(repo: Git, entry: Checkout, state: snapshot.Contents, reason: str) -> str:
        if race == "failure":
            raise OSError("device full")
        ref = save(repo, entry, state, reason)
        if race == "work":
            (lane / "file").write_text("new")
        elif race == "stage":
            repo.at(lane).run("add", "file")
        else:
            repo.run("worktree", "lock", str(lane))
        return ref

    monkeypatch.setattr(snapshot, "save", change)
    result = project.reclaim()
    assert "kept" in result.actions[0]
    assert (lane / "file").read_text() == ("new" if race == "work" else "old")
    assert ("topic" in project.git.refs("refs/hermes/archive/")) == (race != "failure")


def test_sweep_never_invokes_repository_filters(project: Project) -> None:
    path = project.add("topic")
    outside = project.home.path / "marker"
    (path / ".gitattributes").write_text("file filter=inspect\n")
    project.git.run("config", "filter.inspect.clean", f"touch {outside} && cat")
    (path / "file").write_text("change")
    assert project.reclaim().preserved
    assert not outside.exists()
