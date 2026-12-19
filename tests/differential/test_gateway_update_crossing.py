"""The crossing from `main` with a live gateway: `main` installed (`main_install.py`), its gateway running,
`hermes update -y` onto this tree, then what the bridge tells the user to run. The gateway `main` started keeps
`main`'s code until restarted; after `hermes gateway restart --detach` the gateway serving the home is this
tree's, and `main`'s is gone.

Everything happens inside one sandbox invocation: each `Install.run` is its own PID namespace, whose
processes end with it.
"""

from pathlib import Path

from main_install import Install, publish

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
    install = Install.fresh(tmp_path)
    try:
        _crosses_with_a_live_gateway(install, tmp_path)
    finally:
        install.remove()


def _crosses_with_a_live_gateway(install: Install, tmp_path: Path) -> None:
    publish(install, tmp_path, break_lock=False)
    done = install.run("sh", "-c", SCRIPT, timeout=1800)
    live = install.root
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
