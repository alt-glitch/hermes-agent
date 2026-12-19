"""A gateway that wedges before its event loop runs exits with the restart code and leaves its stacks, as `main`'s
start-up watchdog makes it (`hermes_startup_watchdog.py`, OOF-298).

The wedge is outside the tree: a `sitecustomize` on the child's path parks the importing thread forever when the
gateway's host module is imported (an import-time deadlock, the case `main` arms before importing the gateway
for). With a 30 s window and nothing spending CPU, the process must exit 75 (the service manager's restart code)
within one window and a margin, with one JSON line and every thread's stack in
`<home>/logs/gateway-startup-watchdog.log`.
"""

import json
import subprocess
import sys
from pathlib import Path

NEW = Path(sys.executable).with_name("hermes")
WEDGE = '''
import importlib.abc, sys, threading

class _Wedge(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path=None, target=None):
        if name == "hermes.gateway.process.host":
            threading.Event().wait()   # parked forever, no CPU: the deadlock class main saw
        return None

sys.meta_path.insert(0, _Wedge())
'''


def _start(tmp_path: Path, **extra: str) -> tuple[subprocess.Popen[str], Path]:
    home, shim = tmp_path / "home", tmp_path / "shim"
    home.mkdir()
    shim.mkdir()
    (shim / "sitecustomize.py").write_text(WEDGE)
    (home / "config.yaml").write_text("model:\n  default: m\n")
    env = {"PATH": f"{NEW.parent}:/usr/bin:/bin", "HOME": str(tmp_path), "HERMES_HOME": str(home),
           "PYTHONPATH": str(shim), "HERMES_GATEWAY_NO_SUPERVISE": "1", "HERMES_STARTUP_WATCHDOG_TIMEOUT_S": "30",
           **extra}
    child = subprocess.Popen([str(NEW), "gateway", "run"], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             stdin=subprocess.DEVNULL, text=True)
    return child, home


def test_a_start_that_wedges_exits_for_a_restart_with_its_stacks(tmp_path: Path) -> None:
    child, home = _start(tmp_path)
    try:
        code = child.wait(timeout=120)
    finally:
        if child.poll() is None:
            child.kill()
    _out, err = child.communicate()
    assert code == 75, err
    assert "Gateway start-up made no progress for 30s" in err
    dump = (home / "logs" / "gateway-startup-watchdog.log").read_text()
    record = json.loads(dump.splitlines()[0])
    assert record["event"] == "gateway_startup_watchdog" and record["exit_code"] == 75 and record["pid"] == child.pid
    assert "Thread 0x" in dump and "find_spec" in dump   # every thread's stack, the parked one included


def test_a_run_that_ends_before_the_loop_leaves_no_watchdog_behind(tmp_path: Path) -> None:
    """`hermes gateway run` from a named profile no gateway serves is refused (exit 78) before any loop runs; the
    watchdog armed for it stands down, or it would end this process minutes later."""
    import threading
    from types import SimpleNamespace

    from hermes.core.home import Home
    from hermes.gateway import commands

    root = tmp_path / "root"
    named = root / "profiles" / "lab"
    named.mkdir(parents=True)
    (root / "config.yaml").write_text("model:\n  default: m\n")
    (named / "config.yaml").write_text("model:\n  default: m\n")
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "HERMES_HOME": str(named),
           "HERMES_GATEWAY_NO_SUPERVISE": "1"}
    ctx = SimpleNamespace(home=Home.at(named), environ=env, args=SimpleNamespace())
    assert commands.run(ctx) == 78
    assert not [t for t in threading.enumerate() if t.name == "gateway-startup-watchdog" and t.is_alive()]
