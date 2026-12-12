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
from hermes.gateway.process import KANBAN_WORKER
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
        runner = Runner(Home.at(home), _env(home), worker=KANBAN_WORKER)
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
    runner = Runner(Home.at(home), _env(home), worker=KANBAN_WORKER)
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
    runner = Runner(Home.at(tmp_path), env, worker=KANBAN_WORKER)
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
    runner = Runner(home, _env(tmp_path), worker=KANBAN_WORKER)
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
        available = Runner(
            home, {**_env(tmp_path), "HERMES_KANBAN_RATE_LIMIT_COOLDOWN_SECONDS": "0"}, worker=KANBAN_WORKER,
        )
        preview = available.once(available.config(), dry_run=True)
        assert {tid for tid, _, _ in preview.spawned} == {active, quota}


def test_reap_worker_after_closed_run_and_rollback_failed_spawn(tmp_path: Path) -> None:
    env = _env(tmp_path)
    runner = Runner(Home.at(tmp_path), env, worker=KANBAN_WORKER)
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


def test_triage_cli_uses_local_auxiliary_routes_and_holds_graph_until_dependencies_land(tmp_path: Path) -> None:
    home = tmp_path / "home"
    profile = home / "profiles" / "writer"
    profile.mkdir(parents=True)
    (profile / "config.yaml").write_text("{}")
    (profile / "profile.yaml").write_text("description: Write clear final reports\n")
    answer = {"fanout": True, "tasks": [
        {"title": "Research", "assignee": "writer"},
        {"title": "Draft", "parents": [0], "assignee": "unknown"},
    ]}
    spec = routed_provider.serve(
        {}, tmp_path / "spec.jsonl",
        aux_text='Verified\n```json\n{"title":"Precise","body":"A concrete spec"}\n```',
    )
    server = routed_provider.serve({}, tmp_path / "triage.jsonl", aux_text=json.dumps(answer))

    def run(*args: str) -> dict:
        process = subprocess.run([str(HERMES), "kanban", *args, "--json"], env=_env(home),
                                 capture_output=True, text=True, timeout=30)
        assert process.returncode == 0, (process.stdout, process.stderr)
        return json.loads(process.stdout)

    try:
        (home / "config.yaml").write_text(
            "model:\n  provider: custom\n  default: main-fake\n"
            f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n"
            "auxiliary:\n  triage_specifier:\n    model: fake-spec\n"
            f"    base_url: http://127.0.0.1:{spec.server_address[1]}/v1\n"
            "  kanban_decomposer:\n    model: fake-plan\n"
        )
        single = run("create", "rough idea", "--triage", "--tenant", "one")["id"]
        root = run("create", "bigger task", "--triage", "--tenant", "two", "--assignee", "writer")["id"]
        assert run("specify", "--all", "--tenant", "one", "--author", "planner") == {
            "task_id": single, "reason": "specified", "new_title": "Precise", "ok": True,
        }
        expanded = run("decompose", root)
        assert expanded["fanout"] and expanded["ok"]
        research, draft = expanded["child_ids"]
        assert run("decompose", "--all") == {"decomposed": 0, "total": 0}
        with closing(open_board(home / "kanban.db")) as board:
            one, two = board.task(single), board.task(root)
            assert one and one.status == "ready" and one.body == "A concrete spec"
            assert board.comments(single)[0].author == "planner"
            assert two and two.status == "todo" and two.assignee == "writer"
            first, second = board.task(research), board.task(draft)
            assert first and second and first.status == "ready" and second.status == "todo"
            assert first.tenant == second.tenant == "two" and second.assignee == "writer"
            writer = BoardWriter(board.db)
            now = epoch_seconds(time.time())
            writer.complete_by_hand(research, now, summary="checked")
            assert (next_task := board.task(draft)) and next_task.status == "ready"
            writer.complete_by_hand(draft, now, summary="drafted")
            assert (owner := board.task(root)) and owner.status == "ready"
        transcript = (tmp_path / "triage.jsonl").read_text()
        assert "fake-spec" in (tmp_path / "spec.jsonl").read_text()
        assert "fake-plan" in transcript and "Write clear final reports" in transcript
    finally:
        spec.shutdown()
        spec.server_close()
        server.shutdown()
        server.server_close()


def test_gateway_triage_cap_toggle_and_pause_are_read_each_tick(tmp_path: Path) -> None:
    from hermes.store.kanban_workflow import Start

    home = Home.at(tmp_path)
    setting = tmp_path / "config.yaml"

    def configure(enabled: bool) -> None:
        setting.write_text(
            "kanban:\n  auto_decompose_per_tick: 1\n  dispatch_profiles: []\n"
            f"  auto_decompose: {str(enabled).lower()}\n"
        )

    calls = []

    def respond(*args: object, **kwargs: object) -> str:
        calls.append(kwargs["slot"])
        return '{"fanout":false,"title":"Assigned","body":"Spec","assignee":"not-installed"}'

    configure(True)
    runner = Runner(home, _env(tmp_path), worker=KANBAN_WORKER, ask=respond)
    runner.boards.create("ops", {})
    for slug in ("default", "ops"):
        with closing(open_board(runner.boards.database(slug, explicit=True))) as store:
            BoardWriter(store.db).create("idea", epoch_seconds(time.time()), start=Start.TRIAGE)
    runner.gateway_tick()
    assert calls == ["kanban_decomposer"]
    with closing(open_board(tmp_path / "kanban.db")) as store:
        [task] = store.tasks()
        assert task.assignee == "default" and task.status == "ready" and task.body == "Spec"
    configure(False)
    runner.gateway_tick()
    assert len(calls) == 1
    configure(True)
    Estop.of(home).engage("pause")
    runner.gateway_tick()
    assert len(calls) == 1
    with closing(open_board(runner.boards.database("ops", explicit=True))) as store:
        assert len(store.tasks(status="triage")) == 1


def test_triage_rejects_cycles_and_inflight_edits_without_blocking_board_writes(tmp_path: Path) -> None:
    from hermes.kanban.boards import Boards
    from hermes.kanban.triage import Triage
    from hermes.store.kanban_workflow import Start

    boards = Boards.at(tmp_path, _env(tmp_path))
    home = Home.at(tmp_path)
    path = tmp_path / "kanban.db"
    with closing(open_board(path)) as store:
        key = BoardWriter(store.db).create("original", epoch_seconds(time.time()), start=Start.TRIAGE)
    graph = {"fanout": True, "tasks": [{"title": "a", "parents": [1]}, {"title": "b", "parents": [0]}]}

    def cyclic(*args: object, **kwargs: object) -> str:
        return json.dumps(graph)

    cycle = Triage(home, boards, None, cyclic).run(key, decompose=True, author="test")
    assert not cycle.ok and "cycle" in cycle.reason
    with closing(open_board(path)) as store:
        assert len(store.tasks()) == 1 and not store.links() and not store.comments(key)

    def intervening_edit(*args: object, **kwargs: object) -> str:
        # A real second process would time out if the model held the board or its writer lock.
        other = subprocess.run([str(HERMES), "kanban", "edit", key, "--title", "human correction"],
                               env=_env(tmp_path), capture_output=True, text=True, timeout=8)
        assert other.returncode == 0, other.stderr
        return '{"title":"stale model answer","body":"something else"}'

    stale = Triage(home, boards, None, intervening_edit).run(key, decompose=False, author="test")
    assert not stale.ok and "changed" in stale.reason
    with closing(open_board(path)) as store:
        [current] = store.tasks()
        assert current.title == "human correction" and current.status == "triage"
        assert not store.comments(key) and not store.links()


def test_desktop_estimation_and_specification_use_local_auxiliary_routes(tmp_path: Path) -> None:
    from tests.integration.test_rpc_settings import Client

    home = tmp_path / "home"
    home.mkdir()
    spec = routed_provider.serve(
        {}, tmp_path / "spec.jsonl", aux_text='{"title":"Reviewed design","body":"Build the prototype."}',
    )
    estimate = routed_provider.serve(
        {}, tmp_path / "estimate.jsonl", aux_text='Estimate: {"est_tokens":3200,"complexity":"s","rationale":"Local"}',
    )
    try:
        (home / "config.yaml").write_text(
            "model:\n  provider: custom\n  default: fake\n"
            f"  base_url: http://127.0.0.1:{estimate.server_address[1]}/v1\n"
            "auxiliary:\n  triage_specifier:\n    model: local-spec\n"
            f"    base_url: http://127.0.0.1:{spec.server_address[1]}/v1\n"
            "  kanban_estimator:\n    model: local-estimate\n"
        )
        with closing(Client(home)) as client:
            fields = {"title": "Design", "body": "Prototype", "priority": 1, "assignee": "default",
                      "model": None, "effort": "inherit"}
            draft = {"board": "default", "title": "Draft", "body": "rough description"}
            result = {"est_tokens": 3200, "complexity": "S", "rationale": "Local"}
            assert client.ok("kanban.estimate", draft) == result
            card = client.ok("kanban.create", {"board": "default", "request": "spec", "fields": fields,
                                               "workspace": "scratch", "start": "triage"})
            assert client.ok("kanban.estimate", {**draft, "task": card["id"]}) == result
            updated = client.ok("kanban.plan", {"board": "default", "task": card["id"], "decompose": False})
            assert updated["status"] == "ready" and updated["title"] == "Reviewed design"
            assert updated["body"] == "Build the prototype."
            assert "local-spec" in (tmp_path / "spec.jsonl").read_text()
            requests = (tmp_path / "estimate.jsonl").read_text()
            assert "local-estimate" in requests and "rough description" in requests and "Prototype" in requests
    finally:
        spec.shutdown()
        spec.server_close()
        estimate.shutdown()
        estimate.server_close()


def test_worker_receives_fresh_desktop_notes_once_without_echoing_its_own(tmp_path: Path) -> None:
    from tests.integration.test_rpc_settings import Client

    home = tmp_path / "home"
    home.mkdir()
    requests = tmp_path / "notes.jsonl"
    steps = [
        {**_tool("kanban_heartbeat"), "delay": 2},
        _tool("kanban_heartbeat"),
        _tool("kanban_complete", summary="checked"),
    ]
    server = routed_provider.serve({"": steps}, requests)
    try:
        (home / "config.yaml").write_text(
            "model:\n  provider: custom\n  default: fake-model\n"
            f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\nplatform_toolsets:\n  cli: [kanban]\n"
        )
        with closing(Client(home)) as client, closing(open_board(home / "kanban.db")) as store:
            writer = BoardWriter(store.db)
            task = writer.create("Check the build", epoch_seconds(time.time()), assignee="default")
            ref = {"board": "default", "task": task}
            client.ok("kanban.comment", {**ref, "body": "Existing note"})
            assert _dispatch(_env(home))["spawned"]
            deadline = time.monotonic() + 20
            while not requests.exists() and time.monotonic() < deadline:
                time.sleep(0.05)
            assert requests.exists()
            posted = client.ok("kanban.comment", {**ref, "body": "Use the revised requirements"})
            assert posted["author"] == "dashboard"
            writer.comment(task, "default", "My own progress", epoch_seconds(time.time()))
            result = _wait(store, task, home / "kanban" / "logs" / f"{task}.log")
            assert result.status == "done"
            calls = [json.loads(line)["body"] for line in requests.read_text().splitlines()]
            prompts = [json.dumps(call["messages"]) for call in calls if call.get("tools")]
            assert len(prompts) == 3
            assert "Existing note" in prompts[0] and "Use the revised requirements" not in prompts[0]
            for prompt in prompts[1:]:
                assert prompt.count("Existing note") == 1
                assert prompt.count("Use the revised requirements") == 1
                assert "My own progress" not in prompt
    finally:
        server.shutdown()
        server.server_close()
