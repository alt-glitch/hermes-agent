"""The dispatcher as a process on a real board: real passes (`host.one_pass`), real worker processes (`python -m
hermes.services.kanban.worker`), and a stand-in agent each worker runs instead of the assignee's `hermes chat`
(it completes the task through the claim it was given, exits 0 without completing, exits 3, or sleeps). The agent
is another package's program; every kanban piece here is the real one.

Checked: a completed parent promotes its child, which the next pass runs; a clean exit without a verdict is
`main`'s protocol violation and an exit 3 a crash, each booked once by the worker and counted toward the breaker;
a worker killed outright takes its agent with it and the next pass books it; a claim left without a worker
ends at its expiry; while the emergency stop is held nothing starts."""

import json
import logging
import os
import signal
import sys
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from hermes.core.estop import Estop, Gate
from hermes.core.home import Home
from hermes.core.ids import TaskId
from hermes.core.units import epoch_seconds, seconds
from hermes.services.kanban.dispatcher import Caps
from hermes.services.kanban.host import Plan, one_pass
from hermes.services.kanban.worker import PROTOCOL_VIOLATION
from hermes.store.kanban import KanbanStore, Task, open_board
from hermes.store.kanban_claims import ClaimWriter
from hermes.store.kanban_workflow import ClaimLock
from hermes.store.kanban_writes import BoardWriter

AGENT = """
import os, sys, time
from pathlib import Path
from hermes.core.units import epoch_seconds
from hermes.store.kanban import open_board
from hermes.store.kanban_claims import ClaimWriter
from hermes.store.kanban_transaction import claim_of
store = open_board(Path(os.environ["HERMES_KANBAN_DB"]))
task = store.task(os.environ["HERMES_KANBAN_TASK"])
assert os.environ["HERMES_SESSION_SOURCE"] == "kanban" and os.getcwd() == os.environ["HERMES_KANBAN_WORKSPACE"]
mode = task.title
if mode == "complete":
    claim = claim_of(task)
    assert str(claim.run) == os.environ["HERMES_KANBAN_RUN_ID"] and claim.lock == os.environ["HERMES_KANBAN_CLAIM_LOCK"]
    ClaimWriter(store.db).complete(claim, "did it", "summary of " + task.id, epoch_seconds(time.time()))
elif mode == "exit3":
    sys.exit(3)
elif mode == "sleep":
    open(os.environ["HERMES_KANBAN_WORKSPACE"] + "/agent.pid", "w").write(str(os.getpid()))
    time.sleep(600)
"""
TTL = seconds(30)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    home = tmp_path / "root"
    home.mkdir()
    (home / "config.yaml").write_text("")
    return home


def _pass(root: Path, agent: Path, *, paused: bool = False) -> None:
    home = Home.at(root)
    if paused:
        Estop.of(home).engage("test")
    gate = Gate(Estop.of(home), "kanban", logging.getLogger("test"))
    plan = Plan(seconds(1), 2, Caps(), TTL)
    environ = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
    one_pass(root, home, environ, plan, lock=ClaimLock(f"{os.uname().nodename}:{os.getpid()}"), pause=gate,
             agent=(sys.executable, str(agent)))


def _until(check: Callable[[], bool], what: str, limit: float = 60.0) -> None:
    deadline = time.monotonic() + limit
    while time.monotonic() < deadline:
        if check():
            return
        time.sleep(0.2)
    raise AssertionError(f"timed out waiting for {what}")


def _task(store: KanbanStore, task: TaskId) -> Task:
    found = store.task(task)
    assert found is not None
    return found


def _board(root: Path, tmp_path: Path) -> tuple[KanbanStore, BoardWriter, Path]:
    agent = tmp_path / "agent.py"
    agent.write_text(AGENT)
    store = open_board(root / "kanban.db")
    return store, BoardWriter(store.db), agent


def test_a_parent_completes_and_its_child_runs_next(root: Path, tmp_path: Path) -> None:
    store, writer, agent = _board(root, tmp_path)
    now = epoch_seconds(time.time())
    parent = writer.create("complete", now, assignee="default")
    child = writer.create("complete", now, assignee="default", parents=[parent])
    _pass(root, agent)
    _until(lambda: _task(store, parent).status == "done", "the parent's worker to complete")
    assert _task(store, child).status == "ready"  # promoted in the parent's completion
    _pass(root, agent)
    _until(lambda: _task(store, child).status == "done", "the child's worker to complete")
    kinds = [e.kind for e in store.events(child)]
    assert kinds.count("claimed") == 1 and kinds.count("spawned") == 1 and kinds.count("completed") == 1
    assert [r.outcome for r in store.runs(parent)] == ["completed"]
    assert (root / "kanban" / "logs" / f"{parent}.log").exists()
    store.close()


def test_exits_without_a_verdict_are_booked_once(root: Path, tmp_path: Path) -> None:
    store, writer, agent = _board(root, tmp_path)
    now = epoch_seconds(time.time())
    clean = writer.create("exit0", now, assignee="default")
    failed = writer.create("exit3", now, assignee="default")
    _pass(root, agent)
    _until(lambda: all(_task(store, t).status != "running" for t in (clean, failed)), "both workers to be booked")
    run = store.runs(clean)[-1]
    assert (run.outcome, run.error) == ("crashed", PROTOCOL_VIOLATION)
    assert run.metadata["protocol_violation"] is True and run.metadata["exit_code"] == 0
    assert _task(store, clean).status == "ready" and _task(store, clean).consecutive_failures == 1
    run = store.runs(failed)[-1]
    assert run.outcome == "crashed" and run.error is not None and run.error.endswith("exited with code 3")
    assert _task(store, failed).consecutive_failures == 1
    _pass(root, agent)
    _until(lambda: _task(store, failed).status == "blocked", "the second crash to trip the breaker")
    assert [e.kind for e in store.events(failed)].count("gave_up") == 1
    store.close()


def test_a_killed_worker_takes_its_agent_and_is_booked_by_the_next_pass(root: Path, tmp_path: Path) -> None:
    store, writer, agent = _board(root, tmp_path)
    task = writer.create("sleep", epoch_seconds(time.time()), assignee="default")
    _pass(root, agent)
    marker = root / "kanban" / "workspaces" / task / "agent.pid"
    _until(marker.exists, "the agent to start")
    agent_pid, worker_pid = int(marker.read_text()), _task(store, task).worker_pid
    assert worker_pid is not None
    os.kill(worker_pid, signal.SIGKILL)
    _until(lambda: not Path(f"/proc/{agent_pid}").exists() or _zombie(agent_pid), "the agent to die with its worker")
    _pass(root, agent)  # books the dead worker, then starts the task again
    run = store.runs(task)[0]
    assert run.outcome == "crashed" and run.error == f"pid {worker_pid} not alive"
    again = _task(store, task)
    assert again.status == "running" and again.current_run_id != run.id
    _until(lambda: _task(store, task).worker_pid is not None, "the second worker to record itself")
    second = _task(store, task).worker_pid
    assert second is not None and second != worker_pid
    os.kill(second, signal.SIGKILL)  # leave nothing running
    store.close()


def _zombie(pid: int) -> bool:
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] == "Z"
    except OSError:
        return True


def test_a_claim_left_without_a_worker_ends_at_its_expiry(root: Path, tmp_path: Path) -> None:
    """The state a dispatcher leaves when it dies between its claim and the spawn: a claim and nothing else.
    It ends when the claim expires (`main`'s rule: a claimer's death says nothing about a worker it may have
    handed the claim to), and the next pass runs the task."""
    store, writer, agent = _board(root, tmp_path)
    now = epoch_seconds(time.time())
    task = writer.create("complete", now, assignee="default")
    claim = ClaimWriter(store.db).claim(task, ClaimLock(f"{os.uname().nodename}:{_dead_pid()}"), now, seconds(2))
    assert claim is not None
    _pass(root, agent)
    assert _task(store, task).status == "running"  # not expired yet: left alone
    time.sleep(2.5)
    _pass(root, agent)  # expires it (one failure) and starts it again in the same pass
    _until(lambda: _task(store, task).status == "done", "the retried task to complete")
    assert [r.outcome for r in store.runs(task)] == ["reclaimed", "completed"]
    store.close()


def test_nothing_starts_while_paused(root: Path, tmp_path: Path) -> None:
    store, writer, agent = _board(root, tmp_path)
    task = writer.create("complete", epoch_seconds(time.time()), assignee="default")
    _pass(root, agent, paused=True)
    assert _task(store, task).status == "ready" and store.runs(task) == []
    store.close()


def _dead_pid() -> int:
    pid = os.fork()
    if pid == 0:
        os._exit(0)
    os.waitpid(pid, 0)
    return pid


def test_the_worker_refuses_a_claim_that_is_not_its_own(root: Path, tmp_path: Path) -> None:
    import subprocess

    store, writer, _ = _board(root, tmp_path)
    task = writer.create("complete", epoch_seconds(time.time()), assignee="default")
    env = {**{k: v for k, v in os.environ.items() if not k.startswith("HERMES_")},
           "HERMES_KANBAN_TASK": task, "HERMES_KANBAN_RUN_ID": "7", "HERMES_KANBAN_CLAIM_LOCK": "h:1",
           "HERMES_KANBAN_BOARD": "default", "HERMES_KANBAN_DB": str(root / "kanban.db"),
           "HERMES_KANBAN_WORKSPACE": str(tmp_path), "HERMES_KANBAN_LOG": str(tmp_path / "x.log"),
           "HERMES_KANBAN_CLAIM_TTL": "30", "HERMES_PROFILE": "default",
           "HERMES_KANBAN_AGENT_ARGV": json.dumps([sys.executable, "-c", "raise SystemExit(9)"])}
    done = subprocess.run([sys.executable, "-m", "hermes.services.kanban.worker"], env=env, capture_output=True,
                          text=True, timeout=60)
    assert done.returncode == 3 and "is not held" in done.stdout
    assert _task(store, task).status == "ready"
    store.close()


def _repo(path: Path) -> Path:
    import subprocess

    path.mkdir(parents=True)
    for argv in (["init", "-q", "-b", "main"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q",
                                                  "--allow-empty", "-m", "first"]):
        subprocess.run(["git", "-C", str(path), *argv], check=True, capture_output=True)
    return path


def test_a_worktree_task_runs_in_its_own_worktree_on_its_branch(root: Path, tmp_path: Path) -> None:
    from hermes.store.kanban_workflow import Worktree

    store, writer, agent = _board(root, tmp_path)
    repo = _repo(tmp_path / "repo")
    task = writer.create("complete", epoch_seconds(time.time()), assignee="default", workspace=Worktree(repo))
    _pass(root, agent)
    _until(lambda: _task(store, task).status == "done", "the worktree task to complete")
    done = _task(store, task)
    assert done.workspace_path == str(repo / ".worktrees" / task) and done.branch_name == f"wt/{task}"
    assert (repo / ".worktrees" / task / ".git").is_file()  # a linked worktree, not a copy
    store.close()


def test_a_worktree_task_with_no_path_is_anchored_on_the_boards_workdir(root: Path, tmp_path: Path) -> None:
    from hermes.services.kanban import point_board_at
    from hermes.store.kanban_workflow import Worktree

    store, writer, agent = _board(root, tmp_path)
    repo = _repo(tmp_path / "anchor")
    task = writer.create("complete", epoch_seconds(time.time()), assignee="default", workspace=Worktree())
    _pass(root, agent)  # the board names no default_workdir: refused rather than guessed, a spawn failure
    first = store.runs(task)[0]
    assert first.outcome == "spawn_failed" and "has no default_workdir set" in (first.error or "")
    assert point_board_at(root, {}, "default", str(repo))
    _pass(root, agent)
    _until(lambda: _task(store, task).status == "done", "the anchored worktree task to complete")
    assert _task(store, task).workspace_path == str(repo / ".worktrees" / task)
    store.close()


def test_an_agent_past_the_tasks_runtime_limit_is_stopped_and_booked_timed_out(root: Path, tmp_path: Path) -> None:
    store, writer, agent = _board(root, tmp_path)
    task = writer.create("sleep", epoch_seconds(time.time()), assignee="default", max_runtime=seconds(2))
    _pass(root, agent)
    _until(lambda: bool(store.runs(task)) and store.runs(task)[0].outcome == "timed_out", "the limit to stop the agent")
    run = store.runs(task)[0]
    assert run.error is not None and run.error.endswith("> limit 2s")
    assert run.metadata["limit_seconds"] == 2 and run.metadata["pid"]
    marker = root / "kanban" / "workspaces" / task / "agent.pid"
    pid = int(marker.read_text())
    _until(lambda: not Path(f"/proc/{pid}").exists() or _zombie(pid), "the agent to be gone")
    assert _task(store, task).status == "ready" and _task(store, task).consecutive_failures == 1
    store.close()
