"""Kanban runs end to end through the real dispatcher process (`hermes kanban daemon --force`), killed at every step.

The daemon, its workers (`python -m hermes.services.kanban.worker`) and the board are the real ones. The agent each
worker starts is `$HERMES_BIN` (`main`'s override for the worker's `hermes`), here a stand-in that completes its task
through the claim it was handed, after a gate file appears when the task's title says "gated". (The same run with the
real `hermes chat` against the fake model waits on the kanban tool family in `hermes.tools`.)

The crash matrix: the dispatcher SIGKILLed (a) while a worker runs, and so (b) before the tick after a completion;
(c) between its claim and the spawn (the rows that crash leaves, then a fresh daemon); (d) between the spawn and the
worker's record (a worker started by hand on a claim no live dispatcher owns); (e) a worker SIGKILLed while the daemon
runs; (f) a second daemon on the same root. In every case each task ends `done` exactly once, with one completed run.
"""

import json
import os
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from hermes.core.ids import TaskId
from hermes.core.units import epoch_seconds, seconds
from hermes.store.kanban import KanbanStore, Task, open_board
from hermes.store.kanban_claims import ClaimWriter
from hermes.store.kanban_workflow import ClaimLock
from hermes.store.kanban_writes import BoardWriter

HERMES = Path(sys.executable).with_name("hermes")
AGENT = f"""#!{sys.executable}
import os, sys, time
from pathlib import Path
from hermes.core.units import epoch_seconds
from hermes.store.kanban import open_board
from hermes.store.kanban_claims import ClaimWriter
from hermes.store.kanban_transaction import claim_of
task_id = os.environ["HERMES_KANBAN_TASK"]
assert sys.argv[-4:] == ["chat", "-q", f"work kanban task {{task_id}}", "-Q"], sys.argv
store = open_board(Path(os.environ["HERMES_KANBAN_DB"]))
task = store.task(task_id)
Path(os.environ["HERMES_KANBAN_WORKSPACE"], "agent.pid").write_text(str(os.getpid()))
if "gated" in task.title:
    while not Path(os.environ["HERMES_KANBAN_WORKSPACE"], "go").exists():
        time.sleep(0.1)
claim = claim_of(store.task(task_id))
ClaimWriter(store.db).complete(claim, "done", "finished " + task_id, epoch_seconds(time.time()))
"""


@pytest.fixture
def root(tmp_path: Path) -> Path:
    home = tmp_path / "root"
    home.mkdir()
    (home / "config.yaml").write_text("kanban:\n  dispatch_interval_seconds: 1\n")
    agent = tmp_path / "hermes-agent-stand-in"
    agent.write_text(AGENT)
    agent.chmod(0o755)
    return home


def _environ(root: Path) -> dict[str, str]:
    base = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
    return {**base, "HERMES_HOME": str(root), "HERMES_BIN": str(root.parent / "hermes-agent-stand-in")}


def _daemon(root: Path) -> subprocess.Popen[str]:
    return subprocess.Popen([str(HERMES), "kanban", "daemon", "--force", "--interval", "1"], env=_environ(root),
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)


@pytest.fixture
def daemons(root: Path) -> Iterator[list[subprocess.Popen[str]]]:
    started: list[subprocess.Popen[str]] = []
    yield started
    for process in started:
        if process.poll() is None:
            process.kill()
        process.wait(30)
    _stop_workers(root)


def _stop_workers(root: Path) -> None:
    store = open_board(root / "kanban.db")
    for task in store.tasks(status="running"):
        if task.worker_pid:
            try:
                os.kill(task.worker_pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
    store.close()


def _until(check: Callable[[], bool], what: str, limit: float = 90.0) -> None:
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


def _done_once(store: KanbanStore, *tasks: TaskId) -> None:
    for task in tasks:
        assert _task(store, task).status == "done", task
        kinds = [e.kind for e in store.events(task)]
        assert kinds.count("completed") == 1, (task, kinds)
        assert [r.outcome for r in store.runs(task)].count("completed") == 1, task
        assert all(r.ended_at is not None for r in store.runs(task)), task


def _workspace(root: Path, task: TaskId) -> Path:
    return root / "kanban" / "workspaces" / task


def test_the_dispatcher_killed_while_a_worker_runs_and_before_the_next_tick(root: Path, daemons: list) -> None:
    store = open_board(root / "kanban.db")
    writer = BoardWriter(store.db)
    now = epoch_seconds(time.time())
    parent = writer.create("gated parent", now, assignee="default")
    child = writer.create("child", now, assignee="default", parents=[parent])
    daemons.append(_daemon(root))
    _until(lambda: (_workspace(root, parent) / "agent.pid").exists(), "the parent's agent to start")
    daemons[0].send_signal(signal.SIGKILL)  # (a) the dispatcher dies while its worker runs
    daemons[0].wait(30)
    (_workspace(root, parent) / "go").write_text("")
    _until(lambda: _task(store, parent).status == "done", "the worker to finish with no dispatcher alive")
    assert _task(store, child).status == "ready"  # (b) promoted by the completion itself, no tick needed
    daemons.append(_daemon(root))
    _until(lambda: _task(store, child).status == "done", "a fresh dispatcher to run the child")
    _done_once(store, parent, child)
    store.close()


def test_the_dispatcher_killed_between_its_claim_and_the_spawn(root: Path, daemons: list) -> None:
    store = open_board(root / "kanban.db")
    now = epoch_seconds(time.time())
    task = BoardWriter(store.db).create("work", now, assignee="default")
    # (c) what that crash leaves: a claim by a process that is gone, no worker, a short life left.
    gone = ClaimLock(f"{socket.gethostname()}:{_dead_pid()}")
    assert ClaimWriter(store.db).claim(task, gone, now, seconds(3)) is not None
    daemons.append(_daemon(root))
    _until(lambda: _task(store, task).status == "done", "the claim to expire and the task to run again")
    assert [r.outcome for r in store.runs(task)] == ["reclaimed", "completed"]
    _done_once(store, task)
    store.close()


def test_the_dispatcher_killed_between_the_spawn_and_the_record(root: Path, daemons: list) -> None:
    store = open_board(root / "kanban.db")
    now = epoch_seconds(time.time())
    task = BoardWriter(store.db).create("gated work", now, assignee="default")
    gone = ClaimLock(f"{socket.gethostname()}:{_dead_pid()}")
    claim = ClaimWriter(store.db).claim(task, gone, now, seconds(900))
    assert claim is not None
    # (d) the worker the dead dispatcher had started: it records itself on the claim.
    workspace = _workspace(root, task)
    workspace.mkdir(parents=True)
    env = {**_environ(root), "HERMES_KANBAN_TASK": task, "HERMES_KANBAN_RUN_ID": str(claim.run),
           "HERMES_KANBAN_CLAIM_LOCK": gone, "HERMES_KANBAN_BOARD": "default",
           "HERMES_KANBAN_DB": str(root / "kanban.db"), "HERMES_KANBAN_WORKSPACE": str(workspace),
           "HERMES_KANBAN_LOG": str(root / "w.log"), "HERMES_KANBAN_CLAIM_TTL": "900", "HERMES_PROFILE": "default"}
    worker = subprocess.Popen([sys.executable, "-m", "hermes.services.kanban.worker"], env=env, cwd=workspace,
                              stdin=subprocess.DEVNULL, start_new_session=True)
    _until(lambda: _task(store, task).worker_pid == worker.pid, "the worker to record itself")
    daemons.append(_daemon(root))
    time.sleep(3)  # several ticks beside a live worker on a claim no live dispatcher made
    assert [r.outcome for r in store.runs(task)] == [None]  # left alone: one run, still open
    (workspace / "go").write_text("")
    assert worker.wait(60) == 0
    _done_once(store, task)
    store.close()


def test_a_worker_killed_while_the_dispatcher_runs(root: Path, daemons: list) -> None:
    store = open_board(root / "kanban.db")
    task = BoardWriter(store.db).create("gated work", epoch_seconds(time.time()), assignee="default")
    daemons.append(_daemon(root))
    marker = _workspace(root, task) / "agent.pid"
    _until(marker.exists, "the agent to start")
    first = _task(store, task).worker_pid
    assert first is not None
    marker.unlink()
    os.kill(first, signal.SIGKILL)  # (e)
    _until(lambda: marker.exists(), "the dispatcher to book the crash and start the task again")
    (_workspace(root, task) / "go").write_text("")
    _until(lambda: _task(store, task).status == "done", "the second attempt to finish")
    assert [r.outcome for r in store.runs(task)] == ["crashed", "completed"]
    _done_once(store, task)
    store.close()


def test_a_second_dispatcher_on_the_same_root_stands_down(root: Path, daemons: list) -> None:
    daemons.append(_daemon(root))
    time.sleep(2)
    second = _daemon(root)
    daemons.append(second)
    out, _ = second.communicate(timeout=60)
    assert second.returncode == 1 and "another dispatcher is running" in out  # (f)
    assert daemons[0].poll() is None


def _dead_pid() -> int:
    pid = os.fork()
    if pid == 0:
        os._exit(0)
    os.waitpid(pid, 0)
    return pid


def test_kanban_dispatch_runs_one_pass(root: Path) -> None:
    store = open_board(root / "kanban.db")
    task = BoardWriter(store.db).create("work", epoch_seconds(time.time()), assignee="default")
    done = subprocess.run([str(HERMES), "kanban", "dispatch", "--json"], env=_environ(root), capture_output=True,
                          text=True, timeout=120, stdin=subprocess.DEVNULL)
    assert done.returncode == 0, done.stderr
    report = json.loads(done.stdout)
    assert [s["task_id"] for s in report["spawned"]] == [task]
    _until(lambda: _task(store, task).status == "done", "the worker the pass started")
    _done_once(store, task)
    store.close()
