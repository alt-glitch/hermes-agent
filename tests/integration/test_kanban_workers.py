"""Real launch, board lease, process identity, CLI and gateway dispatch on disposable profile trees."""

import json
import os
import sqlite3
import subprocess
import sys
import time
from collections.abc import Mapping
from contextlib import closing
from pathlib import Path

import pytest
from tests.differential import routed_provider

from hermes.core.estop import Estop
from hermes.core.home import Home
from hermes.core.units import epoch_seconds, seconds
from hermes.kanban import workers, workspace
from hermes.kanban.boards import Board
from hermes.kanban.dispatcher import claimer
from hermes.kanban.launch import environment
from hermes.kanban.runner import Runner
from hermes.store.kanban import KanbanStore, Task, open_board
from hermes.store.kanban_workflow import Goal, Worktree
from hermes.store.kanban_writes import BoardWriter

HERMES = Path(sys.executable).with_name("hermes")


def _env(path: Path) -> dict[str, str]:
    return {"PATH": os.environ.get("PATH", ""), "HOME": str(path.parent), "HERMES_HOME": str(path)}


def _dispatch(env: Mapping[str, str], *args: str) -> dict:
    process = subprocess.run(
        [str(HERMES), "kanban", "dispatch", "--json", *args], env=env, capture_output=True, text=True, timeout=30
    )
    assert process.returncode == 0, process.stderr
    return json.loads(process.stdout)


def _wait(store: KanbanStore, tid: str, log: Path) -> Task:
    end = time.monotonic() + 30
    while time.monotonic() < end:
        task = store.task(tid)
        if task and task.status != "running":
            return task
        time.sleep(0.1)
    pytest.fail(log.read_text() if log.exists() else "no worker log")


def _tool(name: str, **args: object) -> dict:
    return {"tool_calls": [{"name": name, "arguments": args}]}


def test_detached_worker_runs_under_the_assignee_after_cli_exits(tmp_path: Path) -> None:
    home = tmp_path / "root"
    target = home / "profiles" / "maker"
    target.mkdir(parents=True)
    server = routed_provider.serve(
        {"": [_tool("kanban_show"), _tool("kanban_complete", summary="ready to ship")]}, tmp_path / "requests.jsonl"
    )
    try:
        (target / "config.yaml").write_text(
            "model:\n  provider: custom\n  default: fake-model\n"
            f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\nplatform_toolsets:\n  cli: [kanban, file]\n"
        )
        with closing(open_board(home / "kanban.db")) as store:
            tid = BoardWriter(store.db).create("build", epoch_seconds(time.time()), assignee="maker")
            scratch = home / "kanban" / "workspaces" / tid
            log = home / "kanban" / "logs" / f"{tid}.log"
            result = _dispatch(_env(home))
            assert result["spawned"] == [{"task_id": tid, "assignee": "maker", "workspace": str(scratch)}]
            task = _wait(store, tid, log)
            assert task.status == "done", (log.read_text(), store.runs(tid))
            (run,) = store.runs(tid)
            assert run.outcome == "completed" and run.summary == "ready to ship" and run.worker_pid
            assert task.worker_pid is None and task.current_run_id is None
            assert task.workspace_path == str(scratch)
            assert len([e for e in store.events(tid) if e.kind == "spawned"]) == 1
            with closing(sqlite3.connect(target / "state.db")) as db:
                assert db.execute("SELECT source,cwd FROM sessions WHERE source='kanban'").fetchall() == [
                    ("kanban", str(scratch))
                ]
    finally:
        server.shutdown()
        server.server_close()


def test_gateway_dispatches_named_board_goal_and_requires_explicit_handoff(tmp_path: Path) -> None:
    home = tmp_path / "root"
    home.mkdir()
    server = routed_provider.serve(
        {"": [{"text": "I finished."}, {"text": "I am done."}]},
        tmp_path / "log",
        aux_text='{"verdict":"done","reason":"looks done"}',
    )
    try:
        (home / "config.yaml").write_text(
            "model:\n  provider: custom\n  default: fake-model\n"
            f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\nplatform_toolsets:\n  cli: [kanban]\n"
            "kanban:\n  dispatch_interval_seconds: 7\n  default_assignee: default\n"
        )
        runner = Runner(Home.at(home), _env(home))
        boards = runner.boards
        boards.write_meta("one", {"name": "One"})
        with closing(open_board(boards.database("one", explicit=True))) as store:
            tid = BoardWriter(store.db).create("prove correctness", epoch_seconds(time.time()), goal=Goal(2))
            log = boards.files("one") / "logs" / f"{tid}.log"
            assert runner.gateway_tick() == 7
            task = _wait(store, tid, log)
            assert task.status == "blocked" and task.assignee == "default", (log.read_text(), store.runs(tid))
            (run,) = store.runs(tid)
            assert run.outcome == "blocked" and run.ended_at
            assert not (home / "kanban.db").exists()
    finally:
        server.shutdown()
        server.server_close()


def test_policy_dry_run_and_profile_isolation(tmp_path: Path) -> None:
    home = tmp_path / "root"
    target = home / "profiles" / "builder"
    target.mkdir(parents=True)
    (target / "config.yaml").write_text("{}")
    (home / ".env").write_text("LANG=private\n")
    env = {**_env(home), "LANG": "private", "CREDENTIAL": "secret", "HERMES_KANBAN_TASK": "stale"}
    clean = environment(Home.at(home), Home.at(target), env)
    assert "CREDENTIAL" not in clean and "LANG" not in clean and "HERMES_KANBAN_TASK" not in clean
    assert clean["HERMES_HOME"] == str(target)
    cfg = home / "config.yaml"
    runner = Runner(Home.at(home), _env(home))
    with closing(open_board(home / "kanban.db")) as store:
        writer = BoardWriter(store.db)
        now = epoch_seconds(time.time())
        one = writer.create("draft", now, priority=9)
        two = writer.create("review", now, assignee="builder")
        unknown = writer.create("unknown", now, assignee="no-one")
        for value in ("null", "[]", "''", "[null, 42]", "{}"):
            cfg.write_text(f"kanban:\n  dispatch_profiles: {value}\n")
            assert runner.once(runner.config(), dry_run=True).spawned == []
        cfg.write_text("kanban:\n  default_assignee: builder\n  max_in_progress_per_profile: 1\n")
        report = _dispatch(_env(home), "--dry-run")
        assert report["spawned"] == [{"task_id": one, "assignee": "builder", "workspace": ""}]
        assert report["skipped_per_profile_capped"] == [{"task_id": two, "assignee": "builder", "current": 1}]
        assert report["skipped_nonspawnable"] == [unknown]
        first = store.task(one)
        assert first and first.assignee is None and store.runs(one) == []
        Estop.of(Home.at(home)).engage("pause")
        paused = runner.once(runner.config())
        assert paused.paused and not paused.spawned


def test_crash_timeout_and_expired_unverifiable_worker(tmp_path: Path) -> None:
    env = _env(tmp_path)
    runner = Runner(Home.at(tmp_path), env)
    with closing(open_board(tmp_path / "kanban.db")) as store:
        writer = BoardWriter(store.db)
        past = epoch_seconds(time.time() - 10)
        dead = writer.create("crash", past, assignee="default", max_retries=1)
        old = writer.create("old pid", past, assignee="default")
        timeout = writer.create("timeout", past, assignee="default", max_runtime=seconds(1))
        child = subprocess.Popen([sys.executable, "-c", "import time;time.sleep(90)"], env=env)
        try:
            for tid, pid, fp in [
                (dead, 2**30, "unverified"),
                (old, os.getpid(), "unverified"),
                (timeout, child.pid, workers.fingerprint(child.pid)),
            ]:
                claim = writer.claim(tid, claimer(), past, seconds(2 if tid == old else 60))
                assert claim
                writer.adopt(claim, pid, fp, past)
            result = runner.once(runner.config(), maximum=0)
            assert result.crashed == [dead] and result.auto_blocked == [dead]
            assert result.timed_out == [timeout] and child.wait(timeout=2)
            assert old not in result.reclaimed and not store.runs(old)[0].ended_at
            assert workers.terminate(os.getpid(), claimer(), "unverified")["signal_refused"]
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=5)


def test_worktree_reuses_dirty_checkout_and_rejects_branch_switch(tmp_path: Path) -> None:
    env = _env(tmp_path)
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(directory: Path, *args: str) -> None:
        subprocess.run(
            ["git", "-C", str(directory), "-c", "user.name=Test", "-c", "user.email=ci@example.invalid", *args],
            capture_output=True,
            check=True,
            env=env,
        )

    git(repo, "init")
    git(repo, "commit", "--allow-empty", "-m", "seed")
    with closing(open_board(tmp_path / "kanban.db")) as store:
        writer = BoardWriter(store.db)
        tid = writer.create("checkout", epoch_seconds(time.time()), workspace=Worktree(repo))
        task = store.task(tid)
        assert task
        board = Board("default", "Default")
        directory, branch = workspace.prepare(board, task, tmp_path, env)
        assert directory != repo and branch
        (directory / "notes").write_text("unfinished")
        assert workspace.prepare(board, task, tmp_path, env) == (directory, branch)
        assert (directory / "notes").read_text() == "unfinished" and not (repo / "notes").exists()
        git(directory, "checkout", "-b", "other")
        with pytest.raises(ValueError, match="different branch"):
            workspace.prepare(board, task, tmp_path, env)


def test_cooldown_and_active_pr_hold_until_expiry_or_handoff(tmp_path: Path) -> None:
    home = Home.at(tmp_path)
    runner = Runner(home, _env(tmp_path))
    with closing(open_board(tmp_path / "kanban.db")) as store:
        writer = BoardWriter(store.db)
        now = epoch_seconds(time.time())
        past = epoch_seconds(now - 5)
        quota = writer.create("limited", past, assignee="default", max_retries=1)
        claimed = writer.claim(quota, claimer(), past)
        assert claimed
        writer.fail(quota, "rate_limited", "429", past, run=claimed.run)
        card = store.task(quota)
        assert card and card.status == "ready" and not card.consecutive_failures
        active = writer.create("existing pull", past, assignee="default")
        writer.comment(active, "author", "check https://github.com/example/task/pull/7", past)
        missing = writer.create("absent", past, assignee="unknown")
        for _ in range(2):
            result = runner.once(runner.config())
            assert not result.spawned
            assert dict(result.guarded) == {quota: "rate_limit_cooldown", active: "active_pr"}
        assert len([e for e in store.events(missing) if e.kind == "skipped_nonspawnable"]) == 1
        writer.assign(active, "default", now)
        assert (active, "active_pr") in runner.once(runner.config(), dry_run=True).guarded
        writer.assign(active, "reviewer", now)
        writer.assign(active, "default", now)
        available = Runner(home, {**_env(tmp_path), "HERMES_KANBAN_RATE_LIMIT_COOLDOWN_SECONDS": "0"})
        preview = available.once(available.config(), dry_run=True)
        assert {tid for tid, _, _ in preview.spawned} == {active, quota}


def test_reap_worker_after_closed_run_and_rollback_failed_spawn(tmp_path: Path) -> None:
    env = _env(tmp_path)
    runner = Runner(Home.at(tmp_path), env)
    with closing(open_board(tmp_path / "kanban.db")) as store:
        writer = BoardWriter(store.db)
        past = epoch_seconds(time.time() - 180)
        tid = writer.create("finished", past, assignee="default")
        claim = writer.claim(tid, claimer(), past)
        assert claim
        child = subprocess.Popen([sys.executable, "-c", "import time;time.sleep(90)"], env=env)
        try:
            writer.adopt(claim, child.pid, workers.fingerprint(child.pid), past)
            writer.complete(claim, None, "done", past)
            bad = writer.create(
                "broken workspace", past, assignee="default", workspace=Worktree(tmp_path), max_retries=1
            )
            result = runner.once(runner.config())
            assert result.reaped == [tid] and child.wait(timeout=2)
            assert store.runs(tid)[0].worker_pid is None
            assert result.spawn_failed == [bad] and result.auto_blocked == [bad]
            failure = store.task(bad)
            assert failure and failure.status == "blocked" and failure.current_run_id is None
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=5)


def test_checkout_cleanup_preserves_dirty_and_unpublished_work(tmp_path: Path) -> None:
    from hermes.core import worktrees

    env = _env(tmp_path)
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(directory: Path, *args: str) -> None:
        subprocess.run(
            ["git", "-C", str(directory), "-c", "user.name=Test", "-c", "user.email=ci@example.invalid", *args],
            capture_output=True, check=True, env=env,
        )

    git(repo, "init")
    git(repo, "commit", "--allow-empty", "-m", "seed")
    checkout, branch = worktrees.prepare(env, repo, "sample", "wt/sample")
    assert not worktrees.retire(env, repo, branch, generated=True)
    assert not worktrees.retire(env, checkout, branch, generated=True)
    git(repo, "update-ref", "refs/remotes/fake/trunk", "HEAD")
    note = checkout / "keep"
    note.write_text("unfinished")
    assert not worktrees.retire(env, checkout, branch, generated=True)
    git(checkout, "add", "keep")
    git(checkout, "commit", "-m", "finish")
    assert not worktrees.retire(env, checkout, branch, generated=True)
    assert note.read_text() == "unfinished"
    git(checkout, "update-ref", "refs/remotes/fake/trunk", "HEAD")
    assert worktrees.retire(env, checkout, branch, generated=True)
    assert not checkout.exists() and (repo / ".git").exists()
