"""The gateway hosts the kanban dispatcher, as `main`'s does: `hermes gateway run` (one loopback platform, so it has
something to serve) dispatches a ready task to its worker without any `kanban daemon`, and with
`kanban.dispatch_in_gateway: false` it leaves the board alone. The agent is the `$HERMES_BIN` stand-in of
`test_services_kanban_daemon.py`."""

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from hermes.core.units import epoch_seconds
from hermes.store.kanban import open_board
from hermes.store.kanban_writes import BoardWriter

HERMES = Path(sys.executable).with_name("hermes")
AGENT = f"""#!{sys.executable}
import os, time
from pathlib import Path
from hermes.core.units import epoch_seconds
from hermes.store.kanban import open_board
from hermes.store.kanban_claims import ClaimWriter
from hermes.store.kanban_transaction import claim_of
store = open_board(Path(os.environ["HERMES_KANBAN_DB"]))
claim = claim_of(store.task(os.environ["HERMES_KANBAN_TASK"]))
ClaimWriter(store.db).complete(claim, "done", "finished by the gateway's worker", epoch_seconds(time.time()))
"""


def _gateway(home: Path, tmp_path: Path, extra: str) -> subprocess.Popen[bytes]:
    (home / "config.yaml").write_text(f"loopback:\n  port: 0\n  home_channel: home\nkanban:\n{extra}")
    (home / ".env").write_text("LOOPBACK_ALLOW_ALL_USERS=true\n")
    agent = tmp_path / "agent-stand-in"
    agent.write_text(AGENT)
    agent.chmod(0o755)
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
    env |= {"HERMES_HOME": str(home), "HERMES_GATEWAY_LOCK_DIR": str(tmp_path / "locks"), "HERMES_BIN": str(agent)}
    return subprocess.Popen([str(HERMES), "gateway", "run"], env=env, cwd=home, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)


@pytest.mark.parametrize("dispatch", [True, False], ids=["dispatch-in-gateway", "dispatch-off"])
def test_the_gateway_runs_the_dispatcher(tmp_path: Path, dispatch: bool) -> None:
    home = tmp_path / "home"
    home.mkdir()
    store = open_board(home / "kanban.db")
    task = BoardWriter(store.db).create("work", epoch_seconds(time.time()), assignee="default")
    extra = "  dispatch_interval_seconds: 1\n" + ("" if dispatch else "  dispatch_in_gateway: false\n")
    gateway = _gateway(home, tmp_path, extra)
    try:
        deadline = time.monotonic() + (90 if dispatch else 15)
        while time.monotonic() < deadline and getattr(store.task(task), "status", None) != "done":
            assert gateway.poll() is None, "the gateway exited"
            time.sleep(0.3)
    finally:
        gateway.send_signal(signal.SIGTERM)
        try:
            gateway.wait(30)
        except subprocess.TimeoutExpired:
            gateway.kill()
    found = store.task(task)
    assert found is not None
    if dispatch:
        assert found.status == "done" and [r.outcome for r in store.runs(task)] == ["completed"]
    else:
        assert found.status == "ready" and store.runs(task) == []
    store.close()
