"""Exercise the remote kernel on a disposable filesystem with the production detached job transport."""

import json
import os
import select
import stat
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path

import pytest

from hermes.core.config.store import Config
from hermes.core.home import Home
from hermes.tools.exec import policy, spawn
from hermes.tools.exec.backends import BackendError, Capabilities, FileJob
from hermes.tools.exec.backends.local import Local
from hermes.tools.exec.code.handler import execute_code
from hermes.tools.exec.environment import Environment
from hermes.tools.registry.surface import ToolSurface
from hermes.tools.registry.types import ConversationState, ToolContext

pytestmark = pytest.mark.platforms("linux")


class Guest:
    name = "ssh"
    caps = Capabilities(isolated=True, host_files=False, pty=False, stdin=False)

    def __init__(self, root: Path) -> None:
        self.home = self.scratch = str(root)
        self.local = Local(bash="/bin/bash", env={"PATH": os.environ["PATH"], "HOME": self.home},
                           skill_env={}, scratch=self.scratch, home=self.home)
        self.starts = 0
        self.background = True
        self.drop_result = False
        self.cancel: Callable[[], object] | None = None
        self.commands: list[str] = []
        self.closed = False

    def run(self, script: str, *, cwd: str, timeout: float, stop: Callable[[], bool],
            stdin: bytes | None = None) -> spawn.Finished:
        assert not self.closed
        self.commands.append(script)
        result = self.local.run(script, cwd=cwd, timeout=timeout, stop=stop, stdin=stdin)
        if self.drop_result and result.output.startswith(b"done "):
            raise BackendError("transport disconnected")
        if self.cancel and "printf 'done '" in script:
            self.cancel()
        return result

    def start(self, script: str, *, cwd: str, pty: bool) -> FileJob:
        self.starts += 1
        if not self.background:
            raise BackendError("background execution unsupported")
        return FileJob(self, script, cwd)

    def close(self) -> None:
        self.closed = True


def _ctx(root: Path, guest: Guest, session: str = "s", *, idle: int = 1800) -> ToolContext:
    host = root / session
    host.mkdir()
    environ = {"HOME": str(host), "TERMINAL_ENV": "ssh", "PATH": os.environ["PATH"]}
    config = Config({"code_execution": {"max_tool_calls": 1, "timeout": 3, "kernel_idle_timeout": idle}})
    ctx = ToolContext(Home.at(host / ".hermes"), host, environ, config, session, "cli", ConversationState())
    env = Environment(guest, policy(config, environ), guest.home)
    ctx.state.extra["exec.environment"] = env
    ctx.state.on_close(env.close)
    return ctx


@pytest.fixture
def context(tmp_path: Path) -> Iterator[tuple[ToolContext, Guest]]:
    root = tmp_path / "remote ' $(false)"
    root.mkdir()
    guest = Guest(root)
    ctx = _ctx(tmp_path, guest)
    try:
        yield ctx, guest
    finally:
        ctx.state.close()
        assert guest.closed
        assert not list(root.glob("hermes_*"))


def _run(ctx: ToolContext, code: str, *, reset: bool = False) -> dict:
    return json.loads(execute_code({"code": code, "reset": reset}, ctx))


def test_kernel_keeps_state_and_rebinds_tool_budget(context: tuple[ToolContext, Guest]) -> None:
    ctx, guest = context
    first = _run(ctx, "from hermes_tools import read_file, write_file\nvalue = 41\n"
                      "print(write_file('note', 'private-text')['bytes_written'], read_file('note'))")
    assert first["status"] == "success", first
    assert first["kernel"] == {"remote": True, "reused": False, "execution_count": 1}
    assert "Tool call limit reached (1)" in first["output"] and first["tool_calls_made"] == 1
    assert (Path(guest.home) / "note").read_text() == "private-text"
    assert not (ctx.cwd / "note").exists()
    state, = Path(guest.home).glob("hermes_exec_*")
    assert stat.S_IMODE(state.stat().st_mode) == 0o700
    assert all(p.stat().st_mode & 0o077 == 0 for p in state.iterdir())
    assert not any("private-text" in c for c in guest.commands)
    second = _run(ctx, "print(value + 1, read_file('note')['text'])")
    assert second["output"] == "42 private-text\n" and second["tool_calls_made"] == 1
    assert second["kernel"] == {"remote": True, "reused": True, "execution_count": 2}
    assert _run(ctx, "raise ValueError('bad')")["status"] == "error"
    assert _run(ctx, "print(value)")["output"] == "41\n"
    reset = _run(ctx, "print('value' in globals())", reset=True)
    assert reset["output"] == "False\n" and reset["kernel"]["state_reset"]
    assert not state.exists() and guest.starts == 2
    assert _run(ctx, "raise SystemExit(7)")["kernel"]["ended"]
    assert not list(Path(guest.home).glob("hermes_*"))


def test_stale_tool_calls_cannot_spend_the_next_cells_grant(context: tuple[ToolContext, Guest]) -> None:
    ctx, guest = context
    first = _run(ctx, "import threading\nfrom hermes_tools import write_file\n"
                      "event, result = threading.Event(), []\n"
                      "def late():\n    event.wait()\n    result.append(write_file('late', 'x'))\n"
                      "thread = threading.Thread(target=late)\nthread.start()")
    assert first["status"] == "success"
    second = _run(ctx, "event.set()\nthread.join()\nprint(result)")
    assert "inactive cell" in second["output"] and second["tool_calls_made"] == 0
    assert not (Path(guest.home) / "late").exists()
    no_tools = replace(ctx, surface=ToolSurface(tools=()))   # a conversation whose toolsets offer none of the seven
    third = _run(no_tools, "import hermes_tools\nprint(hasattr(hermes_tools, 'write_file'))")
    assert third["kernel"]["state_reset"] and third["output"] == "False\n"


def test_different_conversations_do_not_share_a_session(context: tuple[ToolContext, Guest], tmp_path: Path) -> None:
    ctx, guest = context
    assert _run(ctx, "value = 7")["status"] == "success"
    other = _ctx(tmp_path, Guest(Path(guest.home)), "other")
    try:
        assert _run(other, "print('value' in globals())")["output"] == "False\n"
    finally:
        other.state.close()
    assert _run(ctx, "print(value)")["output"] == "7\n"


def test_remote_limit_preserves_state_when_another_chat_cannot_detach(
    context: tuple[ToolContext, Guest], tmp_path: Path,
) -> None:
    ctx, guest = context
    config = Config({"code_execution": {"max_session_kernels": 1}})
    ctx = replace(ctx, config=config)
    peer = Guest(Path(guest.home))
    other = replace(_ctx(tmp_path, peer, "peer"), home=ctx.home, config=config)
    try:
        assert _run(ctx, "value = 27")["status"] == "success"
        peer.background = False
        assert _run(other, "print(1)")["output"] == "1\n"
        assert _run(ctx, "print(value)")["output"] == "27\n"
        peer.background = True
        assert _run(other, "value = 28")["kernel"]["remote"]
        fresh = _run(ctx, "print('value' in globals())")
        assert fresh["kernel"]["state_lost"] and fresh["output"] == "False\n"
    finally:
        other.state.close()


def test_no_detach_falls_back_to_foreground_with_nested_tools(context: tuple[ToolContext, Guest]) -> None:
    ctx, guest = context
    guest.background = False
    result = _run(ctx, "from hermes_tools import write_file\nx = 1\nprint(write_file('note','hello')['bytes_written'])")
    assert result["status"] == "success" and result["tool_calls_made"] == 1 and "kernel" not in result
    assert result["output"].strip() == "5" and (Path(guest.home) / "note").read_text() == "hello"
    assert _run(ctx, "print('x' in globals())")["output"] == "False\n"
    assert _run(ctx, "raise SystemExit(4)")["error"] == "Script exited with code 4"
    assert not list(Path(guest.home).glob("hermes_*"))


def test_lost_reply_never_replays_a_cell(context: tuple[ToolContext, Guest]) -> None:
    ctx, guest = context
    guest.drop_result = True
    result = _run(ctx, "with open('ledger', 'a') as out: out.write('once')")
    assert result["status"] == "error" and result["kernel"]["state_lost"]
    assert (Path(guest.home) / "ledger").read_text() == "once"
    guest.drop_result = False
    assert not _run(ctx, "print(42)")["kernel"]["reused"]


def test_idle_kernel_self_reaps_and_recovers(tmp_path: Path) -> None:
    guest = Guest(tmp_path)
    ctx = _ctx(tmp_path, guest, idle=1)
    try:
        first = _run(ctx, "import os\nvalue = 1\nprint(os.getpid())")
        pidfd = os.pidfd_open(int(first["output"]))
        try:
            assert select.select([pidfd], [], [], 5)[0]
        finally:
            os.close(pidfd)
        recovered = _run(ctx, "print('value' in globals())")
        assert recovered["kernel"]["state_lost"] and recovered["output"] == "False\n"
        died = _run(ctx, "import os\nos._exit(2)")
        assert died["status"] == "error" and died["kernel"]["state_lost"]
    finally:
        ctx.state.close()
        assert not list(tmp_path.glob("hermes_*"))


@pytest.mark.parametrize("cancel", [True, False])
def test_cancel_or_timeout_discards_the_interpreter(context: tuple[ToolContext, Guest], cancel: bool) -> None:
    ctx, guest = context
    if cancel:
        guest.cancel = ctx.cancel.set
    result = _run(ctx, "import time\ntime.sleep(60)")
    assert result["status"] == ("interrupted" if cancel else "timeout")
    assert result["kernel"]["ended"] and result["kernel"]["state_lost"]
    assert not list(Path(guest.home).glob("hermes_*"))


def test_edited_import_warning_and_raw_output(context: tuple[ToolContext, Guest]) -> None:
    ctx, guest = context
    module = Path(guest.home) / "user_module.py"
    module.write_text("value = 3\n")
    first = _run(ctx, "import os, sys\nsys.path.append(os.getcwd())\nimport user_module\nos.write(1, b'raw')")
    assert first["output"] == "raw"
    module.write_text("value = 400\n")
    second = _run(ctx, "print(user_module.value)")
    assert second["output"] == "3\n" and "user_module" in second["kernel"]["warning"]
    assert "warning" not in _run(ctx, "import importlib\nimportlib.reload(user_module)")["kernel"]
    assert _run(ctx, "print(user_module.value)")["output"] == "400\n"
