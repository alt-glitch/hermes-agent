"""A background process left running by a dead server, as `main` and this build take it over.

This build's server runs a turn that starts `sleep 900` in the background and is killed (SIGKILL). Its
`processes.json` is then read by `main`'s own registry (`ProcessRegistry.recover_from_checkpoint`, what every
`main` gateway runs at start; in `main`'s environment through `b.sh`) and by a fresh server of this build:

- a process still running is adopted by both and listed running (`main`: `detached: true`; here:
  `reattached_at`), whichever of the two wrote the file last: `main` takes over what this build left, and this
  build takes over what `main` rewrote with only its own fields (`pid` + `host_start_time`, 7550800d8b);
- a recorded start time that differs from the live process's (the pid was reused) is adopted by neither and its
  stranger is never signalled. INTENDED: `main` then lists nothing for it; here it is listed `lost` with a cause.
"""

import json
import os
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from main_tree import launcher, requires_main
from tests.e2e import test_rpc_process_restart as restart
from tests.e2e.test_rpc_process_restart import Server, _rows, _start_sleeper, _tree

pytestmark = [pytest.mark.platforms("linux"), requires_main]
servers = restart.servers   # the restart tests' fixture, shared

_MAIN = r'''
import json
from terminal_backends.process_registry import process_registry
recovered = process_registry.recover_from_checkpoint()
listed = process_registry.list_sessions(task_id="chat-1")
print(json.dumps({"recovered": recovered,
                  "list": [{k: e.get(k) for k in ("session_id", "status", "detached", "command")} for e in listed]}))
'''


def _main_adopts(home: Path) -> dict[str, Any]:
    env = {**os.environ, "BENCH_HOME": str(home), "BENCH_CWD": str(home)}
    done = subprocess.run([str(launcher()), "python", "-c", _MAIN], capture_output=True, text=True, env=env,
                          timeout=300, check=False)
    assert done.returncode == 0, done.stderr[-3000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


def test_a_live_process_left_by_this_build_is_adopted_by_main_and_back(
        servers: Callable[[], Server], tmp_path: Path) -> None:
    home = tmp_path / "home"
    first = servers()
    process, call = _start_sleeper(first)
    first.crash()
    tree = _tree(_rows(home)[0])

    seen = _main_adopts(home)
    assert seen == {"recovered": 1, "list": [{"session_id": process, "status": "running", "detached": True,
                                              "command": "sleep 900"}]}
    assert tree.members(), "main adopts it; nothing kills it"
    [rewritten] = _rows(home)
    assert "host_id" not in rewritten and rewritten["session_id"] == process   # main kept only its own fields

    second = servers()
    [value] = second.peer.call("processes.list", {"session": "chat-1"})["processes"]
    assert value["id"] == process and value["state"]["kind"] == "running" and value["reattached_at"] is not None
    assert value["started_by"]["call"] is None   # main's rewrite dropped the call; the process is still found
    stopped = second.peer.call("processes.stop", {"session": "chat-1", "process": process})
    assert stopped["state"]["kind"] == "signalled" and not tree.members()
    assert call


def test_a_reused_pid_is_adopted_by_neither_and_never_signalled(
        servers: Callable[[], Server], tmp_path: Path) -> None:
    home = tmp_path / "home"
    first = servers()
    process, _call = _start_sleeper(first)
    first.crash()
    [row] = _rows(home)
    tree = _tree(row)
    stale = {k: v for k, v in row.items() if k not in ("host_id", "exec_tag")}   # main's fields only
    stale["host_start_time"] = row["host_start_time"] - 100_000   # recorded long before the live process began
    (home / "processes.json").write_text(json.dumps([stale]))
    mains = tmp_path / "main-home"
    shutil.copytree(home, mains)

    assert _main_adopts(mains)["list"] == []
    second = servers()
    [value] = second.peer.call("processes.list", {"session": "chat-1"})["processes"]
    assert value["id"] == process and value["state"]["kind"] == "lost"   # INTENDED: main lists nothing
    assert value["state"]["cause"] == "owner_died"
    assert tree.members(), "the live process under that pid is a stranger now: never signalled"
