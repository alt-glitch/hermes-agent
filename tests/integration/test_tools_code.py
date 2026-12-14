"""execute_code with real interpreters: the session kernel keeps state and dies with the conversation,
a script's tool calls run the real handlers under the budget, a call that outlives its cell is
refused, a timeout kills everything the cell started, and the docker backend runs a script inside
its container with tool calls answered by the host."""

import json
import os
import shutil
import subprocess
import time
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.core.units import seconds
from hermes.tools.exec.code.capacity import Capacity, Limits, Owner
from hermes.tools.exec.code.handler import execute_code
from hermes.tools.registry.types import ConversationState, ToolContext

pytestmark = pytest.mark.platforms("linux")


def _ctx(tmp: Path, config: str = "") -> ToolContext:
    home, work = tmp / "home", tmp / "work"
    home.mkdir(exist_ok=True)
    work.mkdir(exist_ok=True)
    (home / "config.yaml").write_text(config, encoding="utf-8")
    environ = {"PATH": os.environ["PATH"], "HOME": str(tmp), "TMPDIR": str(tmp)}
    return ToolContext(home=Home.at(home), cwd=work, environ=environ, config=ConfigStore(home).load(lookup=environ.get),
                       session_id="it", platform="cli", state=ConversationState())


def _run(ctx: ToolContext, code: str, **extra: Any) -> dict[str, Any]:
    return json.loads(execute_code({"code": code, **extra}, ctx))


def _alive(marker: str) -> list[int]:
    found = []
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            if marker.encode() in Path(f"/proc/{pid}/cmdline").read_bytes():
                found.append(int(pid))
        except OSError:
            continue
    return found


def test_the_kernel_keeps_state_and_ends_with_the_conversation(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path)
    assert _run(ctx, "import os\nfrom pathlib import Path\nvalue = 7\nprint(os.getpid())")["status"] == "success"
    first = _run(ctx, "print(value * 6, os.getpid())")
    assert first["output"].split()[0] == "42" and first["kernel"]["reused"]
    pid = int(first["output"].split()[1])
    staging = [p for p in tmp_path.iterdir() if p.name.startswith("hermes_kernel_")]
    reset = _run(ctx, "print('value' in dir())", reset=True)
    assert reset["output"] == "False\n" and reset["kernel"]["state_reset"]
    assert not Path(f"/proc/{pid}").exists() and not any(p.exists() for p in staging)
    ctx.state.close()
    assert not any(p.name.startswith("hermes_kernel_") for p in tmp_path.iterdir())


def test_kernel_cap_respects_profile_and_delegated_children(tmp_path: Path) -> None:
    config = "code_execution:\n  max_session_kernels: 2\n"
    base = _ctx(tmp_path, config)
    sibling = replace(base, state=ConversationState(), session_id="sibling")
    third = replace(base, state=ConversationState(), session_id="third")
    child = replace(base, state=ConversationState(), session_id="child", delegated_for="cli")
    other = replace(base, home=Home.at(tmp_path / "second-profile"), state=ConversationState())
    with ExitStack() as stack:
        for ctx in (base, sibling, third, child, other):
            stack.callback(ctx.state.close)
        assert _run(base, "a=1")["status"] == "success"
        pid = int(_run(sibling, "import os\nb=2\nprint(os.getpid())")["output"])
        assert _run(child, "d=4")["status"] == _run(other, "e=5")["status"] == "success"
        assert _run(base, "print(a)")["output"] == "1\n"
        assert _run(third, "c=3")["status"] == "success"
        assert not Path(f"/proc/{pid}").exists()
        for ctx, name, value in ((base, "a", 1), (third, "c", 3), (child, "d", 4), (other, "e", 5)):
            assert _run(ctx, f"print({name})")["output"] == f"{value}\n"
        fresh = _run(sibling, "print('b' in globals())")
        assert fresh["kernel"]["state_lost"] and fresh["output"] == "False\n"
    assert not list(tmp_path.glob("hermes_kernel_*"))


def test_capacity_protects_attached_cells_and_reaps_idle_owners() -> None:
    pool = Capacity[ExitStack]()
    limit = Limits(1, seconds(10))
    active = Owner[ExitStack]("profile", False)
    newcomer = Owner[ExitStack]("profile", False)
    closed = []
    with pool.attach(active, limit):
        active.current = ExitStack()
        active.current.callback(closed.append, "active")
    with pool.attach(active, limit):
        with pool.attach(newcomer, limit):
            newcomer.current = ExitStack()
            newcomer.current.callback(closed.append, "newcomer")
        assert not closed
    assert closed == ["newcomer"]
    active.last_used -= 20
    with pool.attach(newcomer, limit):
        pass
    assert closed == ["newcomer", "active"] and active.lost


def test_tool_calls_run_the_real_handlers_under_the_budget(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path, "code_execution:\n  max_tool_calls: 2\n")
    script = ("from hermes_tools import write_file, read_file\n"
              "print(write_file('out.txt', 'one\\ntwo\\n')['bytes_written'])\n"
              "print(read_file('out.txt')['text'])\n"
              "print(read_file('out.txt'))")
    result = _run(ctx, script)
    assert (tmp_path / "work" / "out.txt").read_text() == "one\ntwo\n"
    assert result["tool_calls_made"] == 2
    assert result["output"].startswith("8\none\ntwo\n") and "Tool call limit reached (2)" in result["output"]
    assert "tool_errors" not in result  # a refused call is not a failed one
    ctx.state.close()


def test_a_call_that_outlives_its_cell_is_refused(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path)
    script = ("import threading, time\nfrom hermes_tools import write_file\nlate = []\n"
              "def later():\n    time.sleep(0.5)\n    late.append(write_file('late.txt', 'x'))\n"
              "threading.Thread(target=later).start()\nprint('cell done')")
    assert _run(ctx, script)["output"] == "cell done\n"
    time.sleep(1.0)
    after = _run(ctx, "time.sleep(0.2)\nprint(late)")
    assert "No active execute_code cell" in after["output"]
    assert not (tmp_path / "work" / "late.txt").exists()
    ctx.state.close()


def test_a_timeout_kills_every_process_the_cell_started(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path, "code_execution:\n  timeout: 2\n")
    marker = f"hermes-it-{os.getpid()}-{time.monotonic_ns()}"
    script = (f"import subprocess\nsubprocess.Popen(['setsid', 'sh', '-c', 'trap \"\" TERM; sleep 60; : {marker}'])\n"
              f"subprocess.Popen(['sh', '-c', 'sleep 60; : {marker}'])\nimport time\ntime.sleep(30)")
    result = _run(ctx, script)
    assert result["status"] == "timeout" and result["exit_code"] == -1
    assert result["output"].startswith("⏰ Cell timed out after 2s")
    deadline = time.monotonic() + 5
    while _alive(marker) and time.monotonic() < deadline:
        time.sleep(0.1)
    assert _alive(marker) == []
    assert not _run(ctx, "print('kernel' in dir())")["kernel"]["reused"]
    ctx.state.close()


def test_secrets_are_redacted_in_the_output_and_the_spill(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path)
    secret = "ghp_" + "R4tL8wN3jH6yB1cF5dG0sAZq7xK2mP9vXy12"
    result = _run(ctx, f"print('x' * 60000)\nprint('token {secret}')")
    assert secret not in result["output"] and result["stdout_truncated"]
    assert secret not in Path(result["stdout_spill_path"]).read_text()
    assert oct(Path(result["stdout_spill_path"]).stat().st_mode & 0o777) == "0o600"
    ctx.state.close()


# --- docker ------------------------------------------------------------------------------------

def _docker() -> bool:
    docker = shutil.which("docker")
    try:
        return docker is not None and subprocess.run([docker, "version"], capture_output=True, timeout=20,
                                                     check=False).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _image(name: str) -> bool:
    return subprocess.run(["docker", "image", "inspect", name], capture_output=True, check=False).returncode == 0


@pytest.mark.skipif(not _docker(), reason="docker or its daemon is not available")
@pytest.mark.parametrize("image", ["hermes-agent-harness:latest", "debian:trixie-slim"])
def test_the_docker_backend_runs_the_script_in_its_container(tmp_path: Path, image: str) -> None:
    if not _image(image):
        pytest.skip(f"{image} is not on this host")
    ctx = _ctx(tmp_path, f"terminal:\n  backend: docker\n  docker_image: {image}\n  container_persistent: false\n")
    try:
        result = _run(ctx, "import socket\nfrom hermes_tools import read_file\nr = read_file('/no/such/file')\n"
                           "print(socket.gethostname() != __import__('os').uname().nodename or 'same', 'error' in r)")
        if image.startswith("debian"):
            assert result == {"status": "error", "error": "Python 3 is not available in the docker terminal "
                              "environment. Install Python to use execute_code with remote backends.",
                              "tool_calls_made": 0, "duration_seconds": 0}
            return
        assert result["status"] == "success" and result["tool_calls_made"] == 1, result
        assert result["output"].split()[-1] == "True" and result["kernel"]["remote"]
        persisted = _run(ctx, "print('error' in r)")
        assert persisted["kernel"]["reused"] and persisted["output"] == "True\n"
        ended = _run(ctx, "raise SystemExit(4)")
        assert ended["status"] == "success" and ended["kernel"]["ended"]
        assert _run(ctx, "print('r' in globals())")["output"] == "False\n"
    finally:
        ctx.state.close()


def test_skill_key_reaches_running_shell_and_kernel_only_in_this_conversation(tmp_path: Path) -> None:
    from hermes.tools import SecretReply
    from hermes.tools.exec.terminal import terminal
    from hermes.tools.knowledge.skills.tools import skill_view

    ctx = replace(_ctx(tmp_path), ask=lambda _: SecretReply("synthetic-demo"))
    other = replace(ctx, state=ConversationState(), session_id="other")
    skill = ctx.home.path / "skills/demo-keyed"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: demo-keyed\ndescription: Demo\n"
                                    "required_environment_variables: [DEMO_KEY, OPENAI_API_KEY]\n---\nUse it.\n")
    (ctx.home.path / ".env").write_text("OPENAI_API_KEY=provider-value\n")

    def shell(tools: ToolContext, command: str) -> str:
        return json.loads(terminal({"command": command}, tools))["output"]

    try:
        shell(ctx, "export SAVED=kept")
        _run(ctx, "import os; saved = 42")
        result = skill_view({"name": "demo-keyed"}, ctx)
        assert "synthetic-demo" not in result and "provider-value" not in result
        assert shell(ctx, 'test "$DEMO_KEY" = synthetic-demo && echo "$SAVED"') == "kept"
        assert shell(ctx, 'echo "${OPENAI_API_KEY-unset}"') == "unset"
        cell = _run(ctx, "print(saved, os.getenv('DEMO_KEY') == 'synthetic-demo', 'OPENAI_API_KEY' in os.environ)")
        assert cell["kernel"]["reused"] and cell["output"] == "42 True False\n"
        assert shell(ctx, 'echo "$DEMO_KEY"') == "«redacted-secret»"
        assert _run(ctx, "print(os.getenv('DEMO_KEY'))")["output"] == "«redacted-secret»\n"
        assert "OPENAI_API_KEY" in json.loads(result)["env_passthrough_refused"]
        assert shell(other, 'echo "${DEMO_KEY-unset}"') == "unset"
        assert _run(other, "import os; print('DEMO_KEY' in os.environ)")["output"] == "False\n"
        assert all("synthetic-demo" not in p.read_text() for p in tmp_path.glob("hermes-snap-*.sh"))
    finally:
        ctx.state.close()
        other.state.close()
