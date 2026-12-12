"""Inventory and restore against main, using only private repositories with no remote."""

import json
import os
import subprocess
import sys
from pathlib import Path

from main_tree import hermes, launcher, requires_main

pytestmark = requires_main


def _env(folder: Path) -> dict[str, str]:
    return {"PATH": "/usr/bin:/bin", "HOME": str(folder), "GIT_CONFIG_NOSYSTEM": "1", "NO_COLOR": "1",
            "GIT_AUTHOR_DATE": "2026-01-01T00:00:00Z", "GIT_COMMITTER_DATE": "2026-01-01T00:00:00Z"}


def _git(repo: Path, *args: str, data: str = "") -> str:
    git = ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid"]
    return subprocess.run([*git, *args], cwd=repo, env=_env(repo.parent), capture_output=True, text=True,
                          input=data, check=True, timeout=30).stdout.strip()


def _repo(root: Path) -> Path:
    repo = root / "repo"
    repo.mkdir(parents=True)
    _git(repo, "init", "-b", "main")
    (repo / "text").write_text("base\n")
    _git(repo, "add", "text")
    _git(repo, "commit", "-m", "initial")
    return repo


def _run(repo: Path, side: str, *args: str) -> tuple[int, str, str]:
    root = repo.parent
    home = root / side
    home.mkdir(exist_ok=True)
    env = _env(root)
    if side == "main":
        exe = [str(launcher()), str(hermes())]
        env.update(BENCH_HOME=str(home), BENCH_CWD=str(repo))
    else:
        exe = [str(Path(sys.executable).with_name("hermes"))]
        env.update(HERMES_HOME=str(home))
    done = subprocess.run([*exe, "worktree", *args], cwd=repo, capture_output=True, text=True, env=env,
                          input="", timeout=120)
    return done.returncode, done.stdout.replace(str(root), "$ROOT"), done.stderr.replace(str(root), "$ROOT")


def test_all_registered_and_managed_checkouts(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _git(repo, "branch", "old")
    for name in ("clean", "local", "edited", "t_abcdef"):
        path = repo / ".worktrees" / name
        _git(repo, "worktree", "add", "-b", name, str(path))
        if name == "edited":
            (path / "text").write_text("uncommitted")
        if name == "local":
            (path / "text").write_text("unpushed")
            _git(path, "commit", "-am", "local")
    other = tmp_path / "external checkout"
    _git(repo, "worktree", "add", "--detach", str(other))
    _git(repo, "worktree", "lock", str(other))
    for args in ([], ["list", "--older-than", "10"], ["list", "--older-than", "-1"], ["restore", "missing"]):
        assert _run(repo, "main", *args) == _run(repo, "new", *args)
    reports = []
    for side in ("main", "new"):
        code, stdout, stderr = _run(repo, side, "list", "--json")
        assert (code, stderr) == (0, "")
        row = json.loads(stdout)
        for tree in row["trees"]:
            assert abs(tree.pop("age_days")) < 0.01
        reports.append(row)
    assert reports[0] == reports[1]
    assert [tree["verdict"] for tree in reports[1]["trees"]] == ["reap", "keep", "keep", "keep"]
    assert reports[1]["external_trees"][0]["locked"]


def _seed_archive(repo: Path) -> None:
    path = repo / ".worktrees" / "saved"
    head = _git(repo, "rev-parse", "HEAD")
    (repo / "text").write_text("staged\n")
    _git(repo, "add", "text")
    index = _git(repo, "commit-tree", _git(repo, "write-tree"), "-p", head, "-m", "index of saved")
    (repo / "text").write_text("on disk\n")
    (repo / "other").write_bytes(b"\x00\r\n\xff")
    os.symlink("other", repo / "shortcut")
    _git(repo, "add", "-A")
    meta = dict(version=1, name="saved", path=str(path), repo_root=str(repo), branch="saved", head=head,
                index_commit=index, created=1767225600, reason="dirty", skipped_untracked=[])
    sha = _git(repo, "commit-tree", _git(repo, "write-tree"), "-p", head, "-p", index,
               data=f"hermes worktree archive: saved\n\n{json.dumps(meta)}\n")
    _git(repo, "update-ref", "refs/hermes/archive/saved", sha)


def test_restore_index_disk_untracked_and_detached_second_copy(tmp_path: Path) -> None:
    results = []
    for side in ("main", "new"):
        repo = _repo(tmp_path / side)
        _seed_archive(repo)
        report = _run(repo, side, "list", "--json")
        records = json.loads(report[1])
        for entry in records["archives"]:
            # The archive commit message includes the absolute path of this side's repo.
            assert len(entry.pop("sha")) == 40
        steps = [_run(repo, side, "restore", "saved"), _run(repo, side, "restore", "saved"),
                 _run(repo, side, "restore", "refs/hermes/archive/saved", "--path", "../extra")]
        for destination in (repo / ".worktrees/saved", repo.parent / "extra"):
            assert (destination / "text").read_text() == "on disk\n"
            assert _git(destination, "show", ":text") == "staged"
            assert (destination / "other").read_bytes() == b"\x00\r\n\xff"
            assert (destination / "shortcut").readlink() == Path("other")
            assert _git(destination, "status", "--porcelain") == "MM text\n?? other\n?? shortcut"
        results.append((records, steps))
    assert results[0] == results[1]


def test_explicit_reclaim_and_branch_actions(tmp_path: Path) -> None:
    sides = {side: _repo(tmp_path / side) for side in ("main", "new")}
    for repo in sides.values():
        _git(repo, "branch", "merged")
        _git(repo, "worktree", "add", "-b", "clean", ".worktrees/clean")
    steps = [("--dry-run",), ("--dry-run", "--json"), ("--dry-run", "--trees-only"),
             ("--branches-only", "--json"), ("--trees-only", "--json")]
    for flags in steps:
        before, after = (_run(repo, side, "prune", *flags) for side, repo in sides.items())
        if "--json" in flags:
            assert before[::2] == after[::2] == (0, "")
            assert json.loads(before[1]) == json.loads(after[1])
        else:
            assert before == after
    for repo in sides.values():
        assert not (repo / ".worktrees" / "clean").exists()
        assert "merged" not in _git(repo, "branch", "--list")
    assert _git(sides["new"], "branch", "--list", "clean").strip() == "clean"


def test_archives_created_on_either_side_restore_on_the_other(tmp_path: Path) -> None:
    for writer, reader in (("main", "new"), ("new", "main")):
        repo = _repo(tmp_path / writer)
        path = repo / ".worktrees/hermes-old"
        _git(repo, "worktree", "add", "-b", "old", str(path))
        (path / "text").write_text("staged\n")
        _git(path, "add", "text")
        (path / "text").write_bytes(b"first\r\nsecond\r\n")
        (path / "other").write_bytes(b"\x00\xff")
        (path / "link").symlink_to("other")
        admin = Path(_git(path, "rev-parse", "--absolute-git-dir"))
        for item in (*path.iterdir(), admin / "HEAD", admin / "logs/HEAD", path):
            os.utime(item, (100, 100), follow_symlinks=False)
        result = _run(repo, writer, "prune", "--trees-only", "--json")
        assert result[0] == 0 and not path.exists(), result
        assert _git(repo, "rev-parse", "--verify", "refs/hermes/archive/hermes-old")
        assert _run(repo, reader, "restore", "hermes-old")[0] == 0
        assert (path / "text").read_bytes() == b"first\r\nsecond\r\n"
        assert (path / "other").read_bytes() == b"\x00\xff"
        assert (path / "link").readlink() == Path("other")
        assert _git(path, "show", ":text") == "staged"
