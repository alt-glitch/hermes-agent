"""A shared board can have both local and externally owned assignees."""

import time
from contextlib import closing
from pathlib import Path

import pytest
from tests.integration.test_kanban_workers import _dispatch, _env
from tests.integration.test_profile_ownership import _mark

from hermes.core.home import Home
from hermes.core.units import epoch_seconds
from hermes.kanban import acceptance
from hermes.kanban.launch import environment
from hermes.kanban.runner import Runner
from hermes.store.kanban import open_board
from hermes.store.kanban_writes import BoardWriter


def test_remote_assignees_are_not_claimed_or_counted_as_stalled(tmp_path: Path) -> None:
    home = tmp_path / "root"
    work = home / "profiles/work"
    work.mkdir(parents=True)
    (work / "config.yaml").write_text("{}")
    marker = _mark(home, "work")
    env = _env(home)
    runner = Runner(Home.at(home), env)
    with closing(open_board(home / "kanban.db")) as store:
        writer = BoardWriter(store.db)
        remote = writer.create("Remote", epoch_seconds(time.time()), assignee="work")
        result = _dispatch(env, "--dry-run")
        assert result["skipped_nonspawnable"] == [remote] and not result["spawned"]
        attempt = runner.once(runner.config())
        assert attempt.skipped_nonspawnable == [remote]
        assert not attempt.ready_pending and not store.runs(remote)
        local = writer.create("Local", epoch_seconds(time.time()), assignee="default")
        assert [t for t, _, _ in runner.once(runner.config(), dry_run=True).spawned] == [local]
        marker.unlink()
        assert {t for t, _, _ in runner.once(runner.config(), dry_run=True).spawned} == {local, remote}


def test_authority_follows_real_profile_even_with_an_alias(tmp_path: Path) -> None:
    work = tmp_path / "profiles/work"
    work.mkdir(parents=True)
    (work / "config.yaml").write_text("{}")
    link = work.parent / "alias"
    link.symlink_to(work, target_is_directory=True)
    env = _env(tmp_path)
    with closing(open_board(tmp_path / "kanban.db")) as store:
        task = BoardWriter(store.db).create("Linked", epoch_seconds(time.time()), assignee="alias")
        assert _dispatch(env, "--dry-run")["spawned"][0]["task_id"] == task
        _mark(tmp_path, "work")
        assert _dispatch(env, "--dry-run")["skipped_nonspawnable"] == [task]


def test_github_proof_and_worker_start_check_live_profile_ownership(tmp_path: Path) -> None:
    work = tmp_path / "profiles/work"
    work.mkdir(parents=True)
    (work / "config.yaml").write_text("{}")
    (work / ".env").write_text("GH_TOKEN=fixture\n")
    env = _env(tmp_path)
    home = Home.at(tmp_path)
    assert acceptance._environment(home, env, "work")["GH_TOKEN"] == "fixture"
    _mark(tmp_path, "work")
    with pytest.raises(acceptance._Denied):
        acceptance._environment(home, env, "work")
    with pytest.raises(ValueError, match="runs elsewhere"):
        environment(home, Home.at(work), env)


def test_triage_cannot_publish_when_the_profile_moves_while_waiting_for_the_board(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from hermes.core.fs import FileLock
    from hermes.kanban.boards import Boards
    from hermes.kanban.triage import Triage
    from hermes.store.kanban_workflow import Start

    home = Home.at(tmp_path)
    boards = Boards.at(tmp_path, _env(tmp_path))
    path = tmp_path / "kanban.db"
    with closing(open_board(path)) as store:
        key = BoardWriter(store.db).create("original", epoch_seconds(time.time()), start=Start.TRIAGE)
    lock = Boards.lock

    def transfer(board: Boards) -> FileLock:
        _mark(tmp_path, "default")
        return lock(board)

    def propose(*args: object, **kwargs: object) -> str:
        monkeypatch.setattr(Boards, "lock", transfer)
        return '{"title":"stale model answer","body":"something else"}'

    result = Triage(home, boards, None, propose).run(key, decompose=False, author="test")
    assert not result.ok and "runs elsewhere" in result.reason
    with closing(open_board(path)) as store:
        [current] = store.tasks()
        assert current.title == "original" and current.status == "triage"
        assert not store.comments(key) and not store.links()
