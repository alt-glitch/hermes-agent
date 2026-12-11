"""The crossing from `main` with a live gateway: `main` installed (the services lead's sandbox, see
`test_services_update_bridge.py`), its gateway running, `hermes update -y` onto this tree, then what
the bridge tells the user to run. The gateway `main` started keeps `main`'s code until restarted; after
`hermes gateway restart --detach` the gateway serving the home is this tree's, and `main`'s is gone.

Everything happens inside one sandbox invocation: each `sbx.sh` call is its own PID namespace, whose
processes end with it.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from test_services_update_bridge import SANDBOX, _publish, _reset

pytestmark = pytest.mark.skipif(not (SANDBOX / "s1-pristine").is_dir(), reason="HERMES_BRIDGE_SANDBOX not prepared")

SCRIPT = r"""
H=$HERMES_HOME
state() { sed -n 's/.*"gateway_state": *"\([a-z_]*\)".*/\1/p' "$H/gateway_state.json" 2>/dev/null | head -1; }
pid() { sed -n 's/^{"pid": *\([0-9]*\).*/\1/p; s/.*"pid": *\([0-9]*\).*/\1/p' "$H/gateway.pid" 2>/dev/null | head -1; }
hermes gateway run >"$H/../main-gateway.out" 2>&1 &
G=$!
i=0; while [ "$(state)" != running ] && [ $i -lt 600 ]; do sleep 0.2; i=$((i+1)); done
echo "MAIN_STATE=$(state) MAIN_PID=$(pid) G=$G"
hermes update -y >"$H/../update.out" 2>&1; echo "UPDATE=$?"
echo "AFTER_UPDATE_ALIVE=$(kill -0 $G 2>/dev/null && echo yes || echo no)"
echo "PAUSE_RECORDS=$(ls "$H"/.hermes-update-paused-gateways.*.json 2>/dev/null | wc -l)"
hermes gateway restart --detach; echo "RESTART=$?"
echo "PAUSE_RECORDS_AFTER=$(ls "$H"/.hermes-update-paused-gateways.*.json 2>/dev/null | wc -l)"
i=0; while kill -0 $G 2>/dev/null && [ $i -lt 300 ]; do sleep 0.2; i=$((i+1)); done
echo "MAIN_GONE=$(kill -0 $G 2>/dev/null && echo no || echo yes)"
i=0; while [ "$(state)" != running ] && [ $i -lt 300 ]; do sleep 0.2; i=$((i+1)); done
echo "NEW_STATE=$(state) NEW_PID=$(pid)"
hermes gateway status
hermes gateway stop
"""


def test_a_gateway_main_started_is_restarted_onto_this_tree_after_the_update(tmp_path: Path) -> None:
    _publish(tmp_path, break_lock=False)
    live = _reset()
    done = subprocess.run([str(SANDBOX / "sbx.sh"), "sh", "-c", SCRIPT], capture_output=True, text=True,
                          timeout=1800, stdin=subprocess.DEVNULL, env={**os.environ, "S": "s1"})
    out = done.stdout + done.stderr
    (tmp_path / "out.txt").write_text(out)
    lines = dict(part.split("=", 1) for line in out.splitlines() for part in line.split() if "=" in part
                 and part.split("=", 1)[0].isupper())
    assert lines.get("MAIN_STATE") == "running", out
    assert lines.get("UPDATE") == "0", out + (live / "update.out").read_text()
    assert lines.get("RESTART") == "0", out
    assert lines.get("MAIN_GONE") == "yes", out
    assert lines.get("NEW_STATE") == "running" and lines.get("NEW_PID") not in (None, "", lines.get("MAIN_PID")), out
    # `main`'s updater stopped its gateway for the swap and left it for "the next `hermes` command":
    # the restart starts this tree's for that home and retires `main`'s pause record.
    if lines.get("AFTER_UPDATE_ALIVE") == "no":
        assert lines.get("PAUSE_RECORDS") == "1" and "✓ Gateway started on the new version" in out, out
        assert lines.get("PAUSE_RECORDS_AFTER") == "0", out
    assert "✓ Gateway is running (PID:" in out and "Cron jobs: run here for default" in out, out
