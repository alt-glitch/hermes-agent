"""This machine's battery for the terminal's status line (`system.battery`), against main's (`agent/battery.py`, served
by `tui_gateway` `system.battery`): the colour bucket for every percent, charging or not or unknown, and what this
machine reads (its battery, or none), compared field by field."""

import json
import subprocess
from pathlib import Path
from typing import Any

from main_tree import CHECKOUT, environment, requires_main, venv
from tests.e2e import test_rpc_conversation as conversation

from hermes.rpc.handlers.terminal import battery_category

pytestmark = requires_main
world, stdio = conversation.world, conversation.stdio  # the conversation tests' fixtures, shared

PLUGGED: tuple[bool | None, ...] = (True, False, None)
MAINS = """
import json
from agent.battery import BatteryStatus, battery_category, read_battery
colours = {f"{p}:{g}": battery_category(BatteryStatus(True, p, g))
           for p in [None, *range(101)] for g in (True, False, None)}
now = read_battery(use_cache=False)
print(json.dumps({"colours": colours, "now": {"available": now.available, "percent": now.percent,
                                              "plugged": now.plugged, "category": battery_category(now)}}))
"""


def mains(tmp_path: Path) -> dict[str, Any]:
    found = environment()
    env = {"HOME": str(tmp_path), "HERMES_HOME": str(tmp_path / "home"), "PATH": "/usr/bin:/bin",
           **{k: found[k] for k in ("PYTHONPATH", "__HERMES_ACTIVATED", "HERMES_RUNTIME_DIR") if k in found}}
    done = subprocess.run([str(venv() / "bin" / "python"), "-c", MAINS], env=env, cwd=CHECKOUT, capture_output=True,
                          text=True, timeout=120, check=False)
    assert done.returncode == 0, done.stderr[-2000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


def test_the_battery_reads_and_colours_as_mains(stdio: Any, tmp_path: Path) -> None:
    theirs = mains(tmp_path)
    ours = {f"{p}:{g}": battery_category(p, g) for p in [None, *range(101)] for g in PLUGGED}
    assert ours == theirs["colours"]
    peer, _log = stdio([])
    assert peer.call("system.battery", {}) == theirs["now"]
