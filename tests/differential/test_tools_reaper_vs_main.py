"""A conversation's terminal environment left unused past `terminal.lifetime_seconds` is closed, as main's idle
reaper does (terminal_backends/lifecycle.py `_cleanup_inactive_envs`, a pass every 60 s), and the next command
finds what main's finds: the conversation's directory, a fresh shell (exports gone), no note, and the log of a
job that had finished. main runs here through b.sh with its reaper called at once (`lifetime_seconds` 0); ours
with its pass told a time past the default 300 s (the timer that runs it waits that long for real)."""

import json
import time
from pathlib import Path

import pytest
from tests.differential.baseline import requires_baseline, run_baseline
from tests.integration.test_tools_exec_local import _context

from hermes.tools.exec import environment
from hermes.tools.exec.processes_tool import process_manage
from hermes.tools.exec.terminal import terminal
from hermes.tools.registry.types import ToolContext

pytestmark = pytest.mark.platforms("posix")

MAIN = """
import json, os, sys
d = json.load(sys.stdin)["dir"]
os.environ["TERMINAL_ENV"] = "local"
os.environ["TERMINAL_CWD"] = d
from tools.terminal_tool import terminal_tool
from terminal_backends.lifecycle import _cleanup_inactive_envs
from tools.process_manage_tool import _handle_process
T = "reap"
def run(c, **kw):
    return json.loads(terminal_tool(command=c, task_id=T, **kw))
first = run("mkdir -p sub && cd sub && export X=1 && echo started")
bg = run("echo from-bg-job", background=True)
waited = json.loads(_handle_process({"action": "wait", "session_id": bg["session_id"], "timeout": 10}, task_id=T))
kept = run("echo X=$X")["output"]
_cleanup_inactive_envs(0)
after = run("pwd; echo X=$X")
log = json.loads(_handle_process({"action": "log", "session_id": bg["session_id"]}, task_id=T))
print(json.dumps({"first": first["output"], "kept": kept, "after": after["output"].replace(d, "<dir>"),
                  "after_keys": sorted(after), "waited": waited["status"], "log": log["output"]}))
"""


def _ours(ctx: ToolContext) -> dict[str, object]:
    def run(command: str, **args: object) -> dict:
        return json.loads(terminal({"command": command, **args}, ctx))

    def manage(**args: object) -> dict:
        return json.loads(process_manage(args, ctx))

    first = run("mkdir -p sub && cd sub && export X=1 && echo started")
    bg = run("echo from-bg-job", background=True)
    waited = manage(action="wait", session_id=bg["session_id"], timeout=10)
    kept = run("echo X=$X")["output"]
    before = environment.active(ctx.state)
    assert environment.reap(ctx.state, time.monotonic() + 301), "the idle environment was not closed"
    assert before is not None and environment.active(ctx.state) is None
    after = run("pwd; echo X=$X")
    log = manage(action="log", session_id=bg["session_id"])
    return {"first": first["output"], "kept": kept, "after": after["output"].replace(str(ctx.cwd), "<dir>"),
            "after_keys": sorted(after), "waited": waited["status"], "log": log["output"]}


@requires_baseline
def test_an_idle_environment_is_closed_and_the_next_command_finds_what_mains_finds(tmp_path: Path) -> None:
    ctx = _context(tmp_path)
    try:
        ours = _ours(ctx)
    finally:
        ctx.state.close()
    theirs_dir = tmp_path / "main"
    theirs_dir.mkdir()
    theirs = run_baseline(MAIN, {"dir": str(theirs_dir)})
    assert ours == theirs
    assert ours["kept"] == "X=1" and ours["after"] == "<dir>/sub\nX="   # the export went with the reap
