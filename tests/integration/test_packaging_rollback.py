"""A dependency failure must not reset work done since the installer moved a branch."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

INSTALL = Path(__file__).resolve().parents[2] / "packaging/install.sh"
pytestmark = pytest.mark.platforms("posix")


def _git(path: Path, *args: str) -> str:
    env = {"PATH": os.environ["PATH"], "HOME": str(path), "GIT_CONFIG_NOSYSTEM": "1"}
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                          text=True, cwd=path, check=True, capture_output=True, timeout=10, env=env).stdout.strip()


def _stage(repo: Path, stage: str, *args: str, hook: Path | None = None) -> subprocess.CompletedProcess[str]:
    base = repo.parent
    env = {"PATH": str(base / "bin") + os.pathsep + os.environ["PATH"], "HOME": str(base),
           "GIT_CONFIG_NOSYSTEM": "1", "HERMES_HOME": str(base / "profile"), "HERMES_REPO_URL": str(base / "source")}
    if hook:
        env.update(GIT_DIR=str(hook / ".git"), GIT_WORK_TREE=str(hook))
    return subprocess.run(["sh", str(INSTALL), "--stage", stage, "--dir", str(repo), *args],
                          cwd=base, env=env, capture_output=True, text=True, timeout=15)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    source = tmp_path / "source"
    (source / "src/pm").mkdir(parents=True)
    (source / "src/pm/lock.json").write_text("{}")
    (source / "src/pm/__init__.py").touch()
    (source / "src/pm/__main__.py").write_text("raise SystemExit(9)\n")
    (source / ".gitignore").write_text(".hermes/\n")
    _git(source, "init", "-qb", "main")
    _git(source, "add", ".")
    _git(source, "commit", "-qm", "installed")
    checkout = tmp_path / "checkout"
    _git(tmp_path, "clone", "-q", str(source), str(checkout))
    (source / "new").write_text("requires new dependencies")
    _git(source, "add", "new")
    _git(source, "commit", "-qm", "update")
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin/python3.14").symlink_to(sys.executable)
    return checkout


def test_failed_update_restores_the_installed_branch(repo: Path) -> None:
    before = _git(repo, "rev-parse", "HEAD")
    assert _stage(repo, "repository").returncode == 0 and (repo / "new").exists()
    result = _stage(repo, "python-deps")
    assert result.returncode == 1
    assert _git(repo, "rev-parse", "HEAD") == before
    assert _git(repo, "branch", "--show-current") == "main"
    assert not (repo / ".hermes/install-rollback").exists()


@pytest.mark.parametrize("activity", ["commit", "branch", "edit", "moved-branch"])
def test_failed_retry_after_interruption_preserves_user_work(repo: Path, activity: str) -> None:
    upstream = _git(repo.parent / "source", "rev-parse", "HEAD")
    args = ("--commit", upstream) if activity == "moved-branch" else ()
    assert _stage(repo, "repository", *args).returncode == 0
    if activity == "branch":
        _git(repo, "checkout", "-qb", "my-work")
    elif activity == "moved-branch":
        _git(repo, "update-ref", "refs/heads/main", upstream)
    else:
        (repo / "src/pm/lock.json").write_text('{"local": true}')
        if activity == "commit":
            _git(repo, "commit", "-qam", "my changes")
    head = _git(repo, "rev-parse", "HEAD")
    branch = _git(repo, "branch", "--show-current")
    tip = _git(repo, "rev-parse", "main")
    text = (repo / "src/pm/lock.json").read_text()
    assert _stage(repo, "python-deps").returncode == 1
    assert _git(repo, "rev-parse", "HEAD") == head
    assert _git(repo, "branch", "--show-current") == branch
    assert _git(repo, "rev-parse", "main") == tip
    assert (repo / "src/pm/lock.json").read_text() == text


@pytest.mark.parametrize("parent", [False, True])
def test_repository_refuses_redirected_rollback_path(repo: Path, parent: bool) -> None:
    external = repo.parent / "shared"
    external.mkdir()
    note = external / "install-rollback"
    note.write_text("another job")
    if parent:
        (repo / ".hermes").symlink_to(external, target_is_directory=True)
    else:
        (repo / ".hermes").mkdir()
        (repo / ".hermes/install-rollback").symlink_to(note)
    before = _git(repo, "rev-parse", "HEAD")
    result = _stage(repo, "repository")
    assert note.read_text() == "another job"
    assert result.returncode == 1
    assert _git(repo, "rev-parse", "HEAD") == before


@pytest.mark.parametrize("detached", [True, False])
def test_failed_switch_goes_back_without_resetting_another_branch(repo: Path, detached: bool) -> None:
    original = _git(repo, "rev-parse", "HEAD")
    if detached:
        _git(repo, "checkout", "-q", "--detach")
    else:
        _git(repo, "checkout", "-qb", "feature/$project")
    original_branch = _git(repo, "branch", "--show-current")
    result = _stage(repo, "repository")
    assert result.returncode == 0, result.stderr
    updated = _git(repo, "rev-parse", "HEAD")
    assert updated != original
    assert _stage(repo, "python-deps").returncode == 1
    assert _git(repo, "rev-parse", "HEAD") == original
    assert _git(repo, "branch", "--show-current") == original_branch
    assert _git(repo, "rev-parse", "main") == updated


def test_legacy_marker_does_not_authorize_a_reset_after_a_new_commit(repo: Path) -> None:
    original = _git(repo, "rev-parse", "HEAD")
    _git(repo, "commit", "--allow-empty", "-qm", "new work")
    newer = _git(repo, "rev-parse", "HEAD")
    receipt = repo / ".hermes/install-rollback"
    receipt.parent.mkdir()
    receipt.write_text(f"{original} main\n")
    result = _stage(repo, "python-deps")
    assert result.returncode == 1 and "inspect" in result.stderr
    assert _git(repo, "rev-parse", "HEAD") == newer
    assert receipt.read_text() == f"{original} main\n"


def test_concurrent_branch_commit_between_detach_and_restore_wins(repo: Path) -> None:
    result = _stage(repo, "repository")
    assert result.returncode == 0, result.stderr
    hook = repo / ".git/hooks/post-checkout"
    hook.write_text("""#!/bin/sh
set -eu
if ! git symbolic-ref -q HEAD && [ ! -f .git/winner ]; then
    next=$(git -c user.name=peer -c user.email=t@example.com commit-tree main^{tree} -p main -m peer)
    git update-ref refs/heads/main "$next"
    printf '%s' "$next" > .git/winner
fi
""")
    hook.chmod(0o755)
    failed = _stage(repo, "python-deps")
    assert failed.returncode == 1 and "inspect" in failed.stderr
    assert _git(repo, "rev-parse", "main") == (repo / ".git/winner").read_text()


def test_malformed_rollback_marker_is_not_an_installer_file(repo: Path) -> None:
    receipt = repo / ".hermes/install-rollback"
    receipt.parent.mkdir()
    receipt.write_text("keep this note\n")
    before = _git(repo, "rev-parse", "HEAD")
    assert _stage(repo, "repository").returncode != 0
    assert receipt.read_text() == "keep this note\n"
    assert _git(repo, "rev-parse", "HEAD") == before


def test_same_commit_detach_still_restores_the_prior_branch(repo: Path) -> None:
    before = _git(repo, "rev-parse", "HEAD")
    moved = _stage(repo, "repository", "--commit", before)
    assert moved.returncode == 0, moved.stderr
    assert _git(repo, "branch", "--show-current") == ""
    assert _stage(repo, "python-deps").returncode == 1
    assert _git(repo, "branch", "--show-current") == "main"
    assert _git(repo, "rev-parse", "HEAD") == before


def test_local_tag_names_cannot_shadow_remote_or_branch(repo: Path) -> None:
    before = _git(repo, "rev-parse", "HEAD")
    _git(repo, "tag", "origin/main", before)
    _git(repo, "tag", "main", before)
    moved = _stage(repo, "repository")
    assert moved.returncode == 0 and (repo / "new").exists(), moved.stderr
    assert _stage(repo, "python-deps").returncode == 1
    assert _git(repo, "branch", "--show-current") == "main"
    assert _git(repo, "rev-parse", "HEAD") == before


def test_rollback_ignores_hook_variables_for_another_checkout(repo: Path) -> None:
    original = _git(repo, "rev-parse", "HEAD")
    assert _stage(repo, "repository").returncode == 0
    source = repo.parent / "source"
    updated = _git(source, "rev-parse", "HEAD")
    assert _stage(repo, "python-deps", hook=source).returncode == 1
    assert _git(source, "rev-parse", "HEAD") == updated
    assert _git(repo, "rev-parse", "HEAD") == original


def test_completion_escapes_branch_and_never_follows_a_fixed_temp(repo: Path) -> None:
    marker = repo / ".hermes-bootstrap-complete"
    unrelated = repo.parent / "notes"
    unrelated.write_text("keep")
    marker.with_suffix(".tmp").symlink_to(unrelated)
    branch = 'feature/"quoted"'
    result = _stage(repo, "complete", "--branch", branch)
    assert result.returncode == 0, result.stderr
    assert unrelated.read_text() == "keep"
    assert not marker.is_symlink() and json.loads(marker.read_bytes())["pinnedBranch"] == branch
    before = marker.stat().st_ino
    assert _stage(repo, "complete", "--branch", branch).returncode == 0
    assert marker.stat().st_ino == before


@pytest.mark.parametrize("branch", ["main", "rewrite/trial"])
def test_completion_of_another_branch_says_how_to_keep_following_it(repo: Path, branch: str) -> None:
    """`hermes update` follows main as main's does; an install of another branch is told the `--branch` form."""
    result = _stage(repo, "complete", "--branch", branch)
    assert result.returncode == 0, result.stderr
    hint = f"This is a trial install of branch {branch}: update it with hermes update --branch {branch}"
    assert (hint in result.stdout) is (branch != "main"), result.stdout


def test_the_installers_git_never_forks_a_detached_gc_or_maintenance(repo: Path) -> None:
    """`main` ea665a911d: a detached `gc --auto` left by the installer's fetch keeps writing into `.git` after
    it ends, under the update or uninstall that comes next. Every git that touches the checkout says so."""
    log = repo.parent / "git-calls"
    real = subprocess.run(["sh", "-c", "command -v git"], capture_output=True, text=True, check=True).stdout.strip()
    shim = repo.parent / "bin" / "git"
    shim.write_text(f'#!/bin/sh\nprintf "%s\\n" "$*" >> {log}\nexec {real} "$@"\n')
    shim.chmod(0o755)
    for directory in (repo, repo.parent / "fresh"):  # an existing checkout moved forward, and a new clone
        assert _stage(directory, "repository").returncode == 0
    calls = [line for line in log.read_text().splitlines() if " clone " in f" {line} " or "-C " in line]
    assert any(" clone " in f" {line} " for line in calls) and len(calls) > 3
    for line in calls:
        assert line.startswith("-c gc.autoDetach=false -c maintenance.auto=false "), line


def test_completion_rejects_a_directory_in_place_of_its_marker(repo: Path) -> None:
    marker = repo / ".hermes-bootstrap-complete"
    marker.mkdir()
    result = _stage(repo, "complete", "--json")
    assert result.returncode != 0 and json.loads(result.stdout.splitlines()[-1])["ok"] is False
    assert not list(marker.iterdir())


def test_directory_in_place_of_command_is_not_an_install_target(repo: Path) -> None:
    launcher = repo / ".hermes/bin/hermes"
    launcher.parent.mkdir(parents=True)
    launcher.touch(mode=0o755)
    destination = repo.parent / ".local/bin/hermes"
    destination.mkdir(parents=True)
    result = _stage(repo, "command")
    assert result.returncode != 0 and not list(destination.iterdir())


@pytest.mark.parametrize("line", ["# export PATH=$HOME/.local/bin:$PATH", "EXTRAPATH=$HOME/.local/bin",
                                  "echo PATH=$HOME/.local/bin"])
def test_path_setup_ignores_an_unrelated_entry(repo: Path, line: str) -> None:
    launcher = repo / ".hermes/bin/hermes"
    launcher.parent.mkdir(parents=True)
    launcher.touch(mode=0o755)
    rc = repo.parent / ".bashrc"
    rc.write_text(line + "\n")
    assert _stage(repo, "command").returncode == 0
    first = rc.read_text()
    assert first.count(".local/bin") >= 2
    assert (repo.parent / ".local/bin/hermes").resolve() == launcher
    assert _stage(repo, "command").returncode == 0
    assert rc.read_text() == first
