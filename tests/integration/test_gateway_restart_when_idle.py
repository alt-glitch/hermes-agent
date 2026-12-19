"""A restart waits for the gateway to go idle, as `main`'s does (`gateway/restart_when_idle.py`, 579565e0e1).

SIGUSR1, `/restart` and `hermes gateway restart` used to stop the gateway at once, interrupting the turns it
was running. Now the gateway keeps serving, says it is draining for a restart (`gateway_state.json`, which
`hermes gateway status` reads), and restarts at the first moment nothing runs. `hermes gateway restart
--detach` (what `hermes update` calls) waits for that and starts the replacement on its own code; if the
work outlasts its wait, the gateway starts its own successor once idle. Each case runs the real `hermes
gateway run` on a temp home, its API server taking a chat turn the fake model holds open.
"""

import contextlib
import http.client
import json
import os
import signal
import socket
import sqlite3
import subprocess
import threading
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from tests.e2e import fake_provider
from tests.e2e.test_cron_gateway import _record
from tests.integration.test_gateway_lifecycle import HERMES, Gateway, _env
from tests.integration.waiting import until

from hermes.core.home import Home
from hermes.gateway import commands
from hermes.gateway.ondemand import StartOutcome, restart_running

pytestmark = pytest.mark.platforms("posix")
KEY = "restart-key-0123456789abcdef"


class World:
    def __init__(self, home: Path, release: threading.Event, log: Path, port: int) -> None:
        self.home, self.release, self.log, self.port = home, release, log, port
        self.replies: list[tuple[int, Any]] = []

    def asked(self) -> int:
        return sum(1 for row in fake_provider.requests(self.log) if row["body"].get("tools"))

    def state(self) -> dict[str, Any]:
        try:
            return json.loads((self.home / "gateway_state.json").read_text())
        except (OSError, ValueError):
            return {}

    def chat(self, text: str = "first") -> threading.Thread:
        """A chat completion on another thread: its turn runs until `release`."""

        def call() -> None:
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=120)
            body = {"model": "hermes-agent", "messages": [{"role": "user", "content": text}]}
            conn.request("POST", "/v1/chat/completions", json.dumps(body),
                         {"Authorization": f"Bearer {KEY}", "Content-Type": "application/json"})
            response = conn.getresponse()
            self.replies.append((response.status, json.loads(response.read())))
            conn.close()

        thread = threading.Thread(target=call, daemon=True)
        thread.start()
        until(lambda: self.asked() == 1, timeout=60, why="the turn never reached the model")
        return thread

    def answered(self, thread: threading.Thread) -> str:
        thread.join(60)
        status, body = self.replies[-1]
        assert status == 200, body
        return str(body["choices"][0]["message"]["content"])


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    with _world(tmp_path, lambda release: [{"text": "First answer.", "until": release}, {"text": "Later answer."}]) \
            as made:
        yield made


@contextlib.contextmanager
def _world(tmp_path: Path, script: Callable[[threading.Event], list[dict[str, Any]]]) -> Iterator[World]:
    """A home whose API server's model answers *script* (given the event that releases a held reply)."""
    home, log = tmp_path / "home", tmp_path / "requests.jsonl"
    home.mkdir()
    release = threading.Event()
    provider = fake_provider.serve(script(release), log)
    port = _free_port()
    (home / "config.yaml").write_text(
        "model:\n  provider: custom\n  default: fake-model\n"
        f"  base_url: http://127.0.0.1:{provider.server_address[1]}/v1\n  api_key: sk-fake\n")
    (home / ".env").write_text(f"API_SERVER_KEY={KEY}\nAPI_SERVER_PORT={port}\nAPI_SERVER_HOST=127.0.0.1\n")
    try:
        yield World(home, release, log, port)
    finally:
        release.set()
        if (owner := commands.running(Home.at(home))) is not None:   # a replacement this case started
            os.kill(owner.pid, signal.SIGTERM)
            until(lambda: commands.running(Home.at(home)) is None, timeout=60, why="the replacement never stopped")
        provider.shutdown()
        provider.server_close()


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _pid(home: Path) -> int | None:
    owner = commands.running(Home.at(home))
    return owner.pid if owner is not None else None


def test_sigusr1_waits_for_the_running_turn_while_still_serving(world: World) -> None:
    gateway = Gateway(world.home)
    gateway.ready()
    turn = world.chat()
    gateway.proc.send_signal(signal.SIGUSR1)
    state = until(lambda: (s := world.state()).get("gateway_state") == "draining" and s, timeout=30,
                  why="the gateway never said it was draining")
    assert state["restart_requested"] is True and state["active_agents"] >= 1
    status = subprocess.run([*HERMES, "gateway", "status"], env=_env(world.home), capture_output=True, text=True,
                            timeout=90)
    assert "⏳ Gateway draining for restart" in status.stdout
    assert gateway.proc.poll() is None
    world.release.set()
    assert world.answered(turn) == "First answer."   # the turn finished; nothing interrupted it
    assert gateway.finish(60)[0] == 75
    assert _pid(world.home) is None   # a bare SIGUSR1 leaves the relaunch to the service manager, as main's


def test_gateway_restart_waits_for_live_work_then_starts_the_replacement(world: World) -> None:
    gateway = Gateway(world.home)
    gateway.ready()
    turn = world.chat()
    restart = subprocess.Popen([*HERMES, "gateway", "restart", "--detach"], env=_env(world.home),
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    until(lambda: world.state().get("gateway_state") == "draining", timeout=30, why="the restart never asked")
    assert restart.poll() is None and gateway.proc.poll() is None
    world.release.set()
    assert world.answered(turn) == "First answer."
    out, err = restart.communicate(timeout=120)
    assert restart.returncode == 0, out + err
    assert "✓ Gateway restarted on the new version" in out
    assert gateway.finish(60)[0] == 75
    assert _pid(world.home) not in (None, gateway.proc.pid)


def test_work_outlasting_the_wait_leaves_the_restart_to_the_gateway(world: World) -> None:
    gateway = Gateway(world.home)
    gateway.ready()
    turn = world.chat()
    done = restart_running(Home.at(world.home), _env(world.home), idle_wait=0.5)
    assert done.outcome is StartOutcome.PENDING
    assert done.lines[0].startswith("⏳ The gateway restarts on the new version once its live work finishes")
    assert gateway.proc.poll() is None
    world.release.set()
    assert world.answered(turn) == "First answer."
    assert gateway.finish(60)[0] == 75
    until(lambda: _pid(world.home) not in (None, gateway.proc.pid), timeout=60,
          why="the gateway did not start its successor")


def test_a_restart_whose_command_died_still_brings_the_gateway_back(world: World) -> None:
    """The command that asked to start the successor itself is gone (Ctrl+C on `hermes update`, its caller's
    timeout): the gateway starts its own once idle instead of staying down."""
    gateway = Gateway(world.home)
    gateway.ready()
    turn = world.chat()
    restart = subprocess.Popen([*HERMES, "gateway", "restart", "--detach"], env=_env(world.home),
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    until(lambda: world.state().get("gateway_state") == "draining", timeout=30, why="the restart never asked")
    restart.kill()
    restart.wait(30)
    world.release.set()
    assert world.answered(turn) == "First answer."
    assert gateway.finish(60)[0] == 75
    until(lambda: _pid(world.home) not in (None, gateway.proc.pid), timeout=60,
          why="the gateway stayed down after its restart command died")


def test_a_restart_waits_for_a_running_cron_job(world: World) -> None:
    """`main` counts the scheduler's running jobs as work a restart waits for (#60432: a drain that did not killed
    a job's command mid-run). A job due now runs on the gateway; SIGUSR1 arrives while its turn waits on the model;
    the gateway says it is draining for it, the job finishes and is booked completed, and only then does it exit."""
    due = datetime.now(UTC).replace(microsecond=0) - timedelta(seconds=5)
    (world.home / "cron").mkdir(exist_ok=True)
    jobs = {"jobs": [_record("a1b2c3d4e5f6", "inbox", due, deliver="local")], "updated_at": due.isoformat()}
    (world.home / "cron" / "jobs.json").write_text(json.dumps(jobs, indent=2))
    gateway = Gateway(world.home)
    gateway.ready()
    until(lambda: world.asked() == 1, timeout=60, why="the job's turn never reached the model")
    gateway.proc.send_signal(signal.SIGUSR1)
    until(lambda: world.state().get("gateway_state") == "draining", timeout=30,
          why="the gateway did not wait for the running cron job")
    assert gateway.proc.poll() is None
    world.release.set()
    assert gateway.finish(60)[0] == 75
    with sqlite3.connect(world.home / "cron" / "executions.db") as db:
        assert db.execute("SELECT status FROM executions").fetchall() == [("completed",)]


def test_a_restart_waits_for_a_background_delegation(tmp_path: Path) -> None:
    """`main` counts each live background delegation as work a restart waits for (`delegation_units`; proofs'
    formal/gateway_restart): the parent's turn has ended, but its child still runs in this process, and a restart
    then would cut it off. SIGUSR1 while the child waits on the model: the gateway drains, and exits only once the
    child is done."""
    def script(release: threading.Event) -> list[dict[str, Any]]:
        return [{"when": "Survey the notes", "tool_calls": [{"name": "delegate_task",
                                                             "arguments": {"goal": "Count the lines of notes.txt"}}]},
                {"when": "Survey the notes", "text": "One subagent is on it."},
                {"when": "Count the lines", "text": "notes.txt has 3 lines.", "until": release},
                {"when": "Survey the notes", "text": "The subagent counted 3 lines."}]

    with _world(tmp_path, script) as world:
        gateway = Gateway(world.home)
        gateway.ready()
        turn = world.chat("Survey the notes.")
        assert world.answered(turn) == "One subagent is on it."
        until(lambda: world.asked() >= 3, timeout=60, why="the child never reached the model")
        gateway.proc.send_signal(signal.SIGUSR1)
        until(lambda: world.state().get("gateway_state") == "draining", timeout=30,
              why="the gateway did not wait for the running delegation")
        assert gateway.proc.poll() is None
        world.release.set()
        assert gateway.finish(90)[0] == 75
        with sqlite3.connect(world.home / "state.db") as db:
            assert db.execute("SELECT state FROM async_delegations").fetchall() == [("completed",)]


def test_a_restart_does_not_wait_for_a_cron_run_wedged_past_its_allowance(world: World) -> None:
    """`main` 69266ecb42: a cron run going longer than its allowance (the larger of `cron.inflight_max_minutes`
    and twice the job's interval; a one-shot has no interval) is wedged, and the restart is its remedy: the
    drain stops waiting for it. Here the allowance is 3 s and the run's turn never gets its answer."""
    with (world.home / "config.yaml").open("a") as config:
        config.write("cron:\n  inflight_max_minutes: 0.05\n")
    due = datetime.now(UTC).replace(microsecond=0) - timedelta(seconds=5)
    once = {"kind": "once", "run_at": due.isoformat(), "display": "once"}
    (world.home / "cron").mkdir(exist_ok=True)
    jobs = {"jobs": [_record("f6e5d4c3b2a1", "stuck", due, deliver="local", schedule=once, schedule_display="once")],
            "updated_at": due.isoformat()}
    (world.home / "cron" / "jobs.json").write_text(json.dumps(jobs, indent=2))
    gateway = Gateway(world.home)
    gateway.ready()
    until(lambda: world.asked() == 1, timeout=60, why="the job's turn never reached the model")
    gateway.proc.send_signal(signal.SIGUSR1)
    assert gateway.finish(60)[0] == 75
    assert not world.release.is_set()
