"""The crossing from `main`: a gateway `main` itself started keeps running `main`'s code after
`hermes update`. This tree must see it (`hermes gateway status`), never run a second gateway beside it
(`hermes gateway run` refuses), and replace it with one on the new code when asked
(`hermes gateway restart --detach`, what the update bridge runs), on the same home.

Runs `main`'s real gateway (skipped unless `HERMES_BASELINE` is set).
"""

import contextlib
import json
import os
import shlex
import signal
import subprocess
import sys
import time
from pathlib import Path

from baseline import requires_baseline

HERMES = str(Path(sys.executable).parent / "hermes")


def _env(home: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_") or k == "HERMES_BASELINE"}
    return env | {"HERMES_HOME": str(home), "BENCH_HOME": str(home), "TZ": "UTC",
                  "HERMES_GATEWAY_LOCK_DIR": str(home.parent / "locks")}


def _pid(home: Path) -> int | None:
    try:
        return json.loads((home / "gateway.pid").read_text()).get("pid")
    except (OSError, ValueError):
        return None


@requires_baseline
def test_a_gateway_main_started_is_seen_kept_alone_and_replaced(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    (home / "config.yaml").write_text("{}\n")
    prefix = shlex.split(os.environ["HERMES_BASELINE"])
    older = subprocess.Popen([*prefix, "-m", "hermes_cli.main", "gateway", "run"], env=_env(home),
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        deadline = time.monotonic() + 90
        while not ((home / "gateway_state.json").exists() and
                   json.loads((home / "gateway_state.json").read_text()).get("gateway_state") == "running"):
            assert older.poll() is None and time.monotonic() < deadline, "main's gateway never came up"
            time.sleep(0.2)
        main_pid = _pid(home)
        assert main_pid is not None
        run = lambda *args: subprocess.run([HERMES, *args], env=_env(home), capture_output=True, text=True,  # noqa: E731
                                           timeout=120)
        assert f"✓ Gateway is running (PID: {main_pid})" in run("gateway", "status").stdout
        beside = run("gateway", "run")
        assert beside.returncode == 1 and f"A gateway is already running (PID {main_pid})" in beside.stdout
        restarted = run("gateway", "restart", "--detach")
        assert restarted.returncode == 0, restarted.stdout + restarted.stderr
        assert older.wait(timeout=60) is not None
        deadline = time.monotonic() + 30
        # The replacement publishes gateway.pid before its running state. A
        # stale running record from the old process cannot confirm the handoff.
        while True:
            pid = _pid(home)
            state = json.loads((home / "gateway_state.json").read_text())
            if pid not in (None, main_pid) and state["pid"] == pid and state["gateway_state"] == "running":
                break
            assert time.monotonic() < deadline, "no running replacement gateway"
            time.sleep(0.1)
        assert state["argv"][1:] == ["--ensure", "--profile=default"], state
        assert Path(state["hermes_home"]) == home
    finally:
        if older.poll() is None:
            os.killpg(older.pid, signal.SIGKILL)
        pid = _pid(home)
        if pid:
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, signal.SIGTERM)
