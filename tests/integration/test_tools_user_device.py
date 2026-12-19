"""`device="user"`: tool calls that run on the user's own computer through the Desktop app's `device.*` requests.

The Desktop is played by a scripted route whose `device.exec` runs real bash in a folder standing for the user's
computer. Every case goes through `dispatch.run`, the path a model's call takes. Behaviours are `main`'s
(tools/user_device, terminal_backends/device.py) and the fixes behind them, named per test.
"""

import json
import os
import subprocess
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from hermes.core.config.store import Config
from hermes.core.home import Home
from hermes.model import Cancel, ToolCall
from hermes.tools import ConversationState, SurfaceContext, ToolContext, build_surface
from hermes.tools.device.descriptor import UserDevice, agent_host_summary
from hermes.tools.device.dispatch import run_on_device
from hermes.tools.device.route import DeviceRequestError, GrantBook
from hermes.tools.device.routing import NOT_CONNECTED_ERROR, WITHDRAWN_ERROR
from hermes.tools.device.schema import device_property, offered
from hermes.tools.exec.environment import close
from hermes.tools.registry import dispatch
from hermes.tools.registry.surface import ToolSurface

pytestmark = pytest.mark.platforms("posix")

type Answer = Callable[[Mapping[str, Any]], Mapping[str, Any]]


class Computer:
    """The Desktop and the computer it runs on: grants it minted, commands run in its own folder."""

    def __init__(self, root: Path, *, scope: str = "once") -> None:
        self.root = root
        root.mkdir(parents=True, exist_ok=True)
        self.device = UserDevice(device_id="dev-12345678", os="linux", os_version="Linux 6.1 (test)",
                                 arch="x86_64", hostname="laptop", username="ana", home=str(root), shell="bash 5.2",
                                 shell_available=True, cwd=str(root), temp_dir=str(root / ".tmp"))
        (root / ".tmp").mkdir(exist_ok=True)
        self.grants = GrantBook()
        self.withdrawn = False
        self.online = True
        self.scope = scope
        self.minted: set[str] = set()
        self.sent: list[tuple[str, dict[str, Any]]] = []
        self.authorize: Answer | None = None
        self.forget_next_exec = False
        self.refuse_next_exec = False
        self.keeps: int | None = None   # the Desktop keeps only this much of an exec's output (its tail)
        self._lock = threading.Lock()

    def connected(self) -> bool:
        return self.online

    def request(self, method: str, params: Mapping[str, Any], *, timeout: float,
                cancelled: Callable[[], bool]) -> Mapping[str, Any]:
        with self._lock:
            self.sent.append((method, dict(params)))
        if not self.online:
            raise DeviceRequestError(0, "the Hermes Desktop app is not connected")
        if method == "device.authorize":
            if self.authorize is not None:
                return self.authorize(params)
            grant = f"g{len(self.minted)}"
            self.minted.add(grant)
            return {"grant": grant, "scope": self.scope}
        if method == "device.release":
            self.minted.discard(str(params["grant"]))
            return {}
        if method == "device.cancel":
            return {}
        if method != "device.exec":
            raise DeviceRequestError(4500, f"unknown {method}")
        if self.refuse_next_exec:  # the app could not start it
            self.refuse_next_exec = False
            raise DeviceRequestError(4500, "the shell could not be started")
        if self.forget_next_exec:  # the app restarted: it no longer knows any grant
            self.forget_next_exec = False
            self.minted.clear()
        if params["grant"] not in self.minted:
            raise DeviceRequestError(4403, "unknown grant")
        if "hang-forever" in params["command"]:  # an app that never answers: wait until the server gives up
            gave_up, until = threading.Event(), time.monotonic() + 45  # bounded: a server that never gives up fails
            while not cancelled() and time.monotonic() < until:
                gave_up.wait(0.05)
            raise DeviceRequestError(0, "the request was stopped")
        env = {"HOME": str(self.root), "PATH": os.environ["PATH"], "LANG": "C.UTF-8"}
        done = subprocess.run(["bash", "-c", params["command"]], cwd=self.root, env=env, capture_output=True,
                              input=params.get("stdin", ""), text=True, timeout=params["timeout_s"])
        output = done.stdout + done.stderr
        if self.keeps is not None and len(output) > self.keeps:
            return {"output": output[-self.keeps:], "exit_code": done.returncode, "truncated": True}
        return {"output": output, "exit_code": done.returncode}

    def methods(self) -> list[str]:
        return [method for method, _ in self.sent]


def _context(tmp_path: Path, computer: Computer | None, **environ: str) -> ToolContext:
    host = tmp_path / "host"
    host.mkdir()
    env = {"HOME": str(host), "PATH": os.environ["PATH"], **environ}
    return ToolContext(Home.at(host / ".hermes"), host, env, Config({}), "s", "desktop", ConversationState(),
                       user_device=computer, device_dispatch=run_on_device)


def _surface(ctx: ToolContext, device: UserDevice | None) -> ToolSurface:
    built = build_surface(SurfaceContext("desktop", "claude-x", "anthropic", False, ctx.config, ctx.environ,
                                         enabled_toolsets=("file", "terminal"), assume_available=True))
    return offered(built, device, agent_host_summary("local"))


def _caller(ctx: ToolContext, surface: ToolSurface) -> Callable[..., dict[str, Any]]:
    def call(tool: str, **args: object) -> dict[str, Any]:
        return json.loads(dispatch.run(ToolCall("call-1", tool, json.dumps(args)), surface, ctx).outcome.content)
    return call


@pytest.fixture
def computer(tmp_path: Path) -> Computer:
    return Computer(tmp_path / "laptop")


def test_a_write_lands_on_the_users_computer_with_consent(tmp_path: Path, computer: Computer) -> None:
    ctx = _context(tmp_path, computer)
    call = _caller(ctx, _surface(ctx, computer.device))
    written = call("write_file", path="notes.txt", content="hello\n", device="user")
    assert written["bytes_written"] == 6 and "_warning" not in written
    assert (computer.root / "notes.txt").read_text() == "hello\n"
    assert not (ctx.cwd / "notes.txt").exists()
    method, asked = computer.sent[0]
    assert method == "device.authorize"
    assert asked == {"device_id": "dev-12345678", "tool": "write_file", "summary": "Write notes.txt",
                     "detail": "hello\n", "tool_call_id": "call-1"}
    # A once-grant goes back when the call ends; a later call asks again.
    assert computer.methods()[-1] == "device.release" and not computer.minted
    assert call("read_file", path="notes.txt", device="user")["content"] == "1|hello"
    assert computer.methods().count("device.authorize") == 2
    close(ctx.state)


def test_commands_on_the_users_computer_start_from_its_login_shell(tmp_path: Path, computer: Computer) -> None:
    """main's DeviceEnvironment runs `init_session` like every backend: the first exec (under the call's grant) takes
    the snapshot from a login shell there, so what the user's ~/.profile sets (PATH, variables, functions) is there
    for commands the app runs with `bash -c`."""
    (computer.root / "bin").mkdir()
    (computer.root / "bin" / "mytool").write_text("#!/bin/sh\necho tool-ran\n")
    (computer.root / "bin" / "mytool").chmod(0o755)
    (computer.root / ".profile").write_text(
        'export FROM_PROFILE=laptop\nPATH="$HOME/bin:$PATH"\ngreet() { echo "hi $1"; }\n')
    ctx = _context(tmp_path, computer)
    call = _caller(ctx, _surface(ctx, computer.device))
    ran = call("terminal", command="echo $FROM_PROFILE; mytool; greet ana", device="user")
    assert ran["output"].splitlines() == ["laptop", "tool-ran", "hi ana"]
    assert computer.methods()[:3] == ["device.authorize", "device.exec", "device.exec"]
    assert "FROM_PROFILE" not in call("terminal", command="env")["output"]   # the agent's own terminal: untouched
    close(ctx.state)


def test_a_login_snapshot_a_stopped_call_never_sent_is_taken_by_the_next_call(
        tmp_path: Path, computer: Computer) -> None:
    """The first call is stopped while its consent card is up, so its seed is never sent (main 06b9904d6d): the
    device's environment is not left without the profile for the rest of the chat; the next call takes it."""
    (computer.root / ".profile").write_text("export FROM_PROFILE=laptop\n")
    base = _context(tmp_path, computer)
    surface = _surface(base, computer.device)
    stopped = Cancel()

    def authorize(params: Mapping[str, Any]) -> Mapping[str, Any]:
        stopped.set()
        computer.minted.add("late")
        return {"grant": "late", "scope": "once"}

    computer.authorize = authorize
    dispatch.run(ToolCall("1", "terminal", json.dumps({"command": "true", "device": "user"})), surface,
                 replace(base, cancel=stopped))
    assert "device.exec" not in computer.methods()
    computer.authorize = None
    call = _caller(base, surface)
    assert call("terminal", command="echo [$FROM_PROFILE]", device="user")["output"].strip() == "[laptop]"
    assert call("terminal", command="echo [$FROM_PROFILE]", device="user")["output"].strip() == "[laptop]"
    assert computer.methods().count("device.exec") == 3   # the seed once, then the two commands
    close(base.state)


def test_a_login_snapshot_the_app_refused_is_taken_again_under_the_same_grant(
        tmp_path: Path, computer: Computer) -> None:
    """A seed exec the app refused is tried again when the call reaches the terminal, under the call's own grant:
    the command still runs with the grant the person gave (no second consent card) and sees the profile."""
    (computer.root / ".profile").write_text("export FROM_PROFILE=laptop\n")
    ctx = _context(tmp_path, computer)
    call = _caller(ctx, _surface(ctx, computer.device))
    computer.refuse_next_exec = True
    assert call("terminal", command="echo [$FROM_PROFILE]", device="user")["output"].strip() == "[laptop]"
    assert computer.methods().count("device.authorize") == 1
    assert computer.methods().count("device.exec") == 3   # the refused seed, the seed, the command
    close(ctx.state)


def test_a_broad_search_on_the_users_computer_fits_what_the_desktop_keeps(tmp_path: Path, computer: Computer) -> None:
    """The Desktop keeps about the last 1 MiB of an exec's output (main's device.py fetches in 512 KiB chunks for it).
    A search matching far more than that still answers its page, and says there is more."""
    (computer.root / "big").mkdir()
    for n in range(40):
        (computer.root / "big" / f"f{n:02}.txt").write_text("".join(f"needle {i} {'x' * 60}\n" for i in range(800)))
    computer.keeps = 1024 * 1024
    ctx = _context(tmp_path, computer)
    call = _caller(ctx, _surface(ctx, computer.device))
    found = call("search_files", pattern="needle", path="big", device="user")
    assert found["matches_text"].count("needle") == 50 and found["truncated"] is True, str(found)[:300]
    close(ctx.state)


def test_the_device_keeps_its_own_directory_and_the_agents_terminal_is_untouched(
        tmp_path: Path, computer: Computer) -> None:
    """main 5d70920c37: a device task keeps its own cwd record; the agent's terminal never runs in the user's
    directory."""
    (computer.root / "proj").mkdir()
    ctx = _context(tmp_path, computer)
    call = _caller(ctx, _surface(ctx, computer.device))
    assert call("terminal", command="pwd")["output"].strip() == str(ctx.cwd)
    assert call("terminal", command="cd proj && pwd", device="user")["output"].strip() == str(computer.root / "proj")
    assert call("terminal", command="pwd")["output"].strip() == str(ctx.cwd)
    assert call("terminal", command="pwd", device="user")["output"].strip() == str(computer.root / "proj")
    assert call("terminal", command="pwd", device="agent")["output"].strip() == str(ctx.cwd)
    close(ctx.state)


def test_the_agents_cd_never_moves_where_device_file_calls_start(tmp_path: Path, computer: Computer) -> None:
    """The other direction of main 5d70920c37, with file tools that follow the agent's terminal (harness item 51):
    after the agent's terminal moves into a subdirectory, a relative path on the user's computer still starts in
    the device's own directory, and no OUTSIDE-the-workspace warning (the agent's workspace) is attached to it."""
    (ctx_sub := tmp_path / "agent-sub").mkdir()
    ctx = _context(tmp_path, computer)
    call = _caller(ctx, _surface(ctx, computer.device))
    assert call("terminal", command=f"cd {ctx_sub} && pwd")["output"].strip() == str(ctx_sub)
    written = call("write_file", path="notes.txt", content="on the laptop\n", device="user")
    assert "_warning" not in written
    assert (computer.root / "notes.txt").read_text() == "on the laptop\n"
    assert not (ctx_sub / "notes.txt").exists()
    assert call("read_file", path="notes.txt", device="user")["content"] == "1|on the laptop"
    assert call("terminal", command="pwd")["output"].strip() == str(ctx_sub)
    close(ctx.state)


def test_a_session_grant_is_reused_until_the_app_forgets_it_then_asked_once(
        tmp_path: Path) -> None:
    """main b9203ccd98: a device call whose grant the app forgot asks for consent again once."""
    computer = Computer(tmp_path / "laptop", scope="session")
    ctx = _context(tmp_path, computer)
    call = _caller(ctx, _surface(ctx, computer.device))
    assert call("terminal", command="echo one", device="user")["output"].strip() == "one"
    assert call("terminal", command="echo two", device="user")["output"].strip() == "two"
    assert computer.methods().count("device.authorize") == 1
    computer.forget_next_exec = True
    assert call("terminal", command="echo three", device="user")["output"].strip() == "three"
    assert computer.methods().count("device.authorize") == 2
    assert "device.release" not in computer.methods()
    close(ctx.state)


def test_refusals_say_why_in_mains_words_and_run_nothing(tmp_path: Path, computer: Computer) -> None:
    ctx = _context(tmp_path, computer)
    call = _caller(ctx, _surface(ctx, computer.device))
    computer.withdrawn = True
    assert call("terminal", command="touch x", device="user") == {"success": False, "error": WITHDRAWN_ERROR}
    computer.withdrawn, computer.online = False, False
    assert call("terminal", command="touch x", device="user") == {"success": False, "error": NOT_CONNECTED_ERROR}
    assert computer.sent == []
    computer.online = True
    computer.authorize = lambda params: {"denied": True, "reason": "off"}
    assert call("terminal", command="touch x", device="user") == {"success": False, "error": (
        "The user declined to let you run a command: touch x on their computer because \"Execution on this "
        "computer\" is turned off for you in the Hermes Desktop app. Do not retry the same action there unless the "
        "user asks; ask them, or use device=\"agent\".")}
    computer.authorize = lambda params: {"denied": True}
    assert call("write_file", path="x", content="", device="user")["error"].startswith(
        "The user declined to let you write x on their computer. ")
    assert call("terminal", command="true", device="phone") == {
        "error": "device must be \"agent\" or \"user\", not 'phone'."}
    assert not (computer.root / "x").exists() and not (ctx.cwd / "x").exists()
    assert computer.methods() == ["device.authorize", "device.authorize"]


def test_no_device_no_parameter_and_a_user_call_is_refused(tmp_path: Path, computer: Computer) -> None:
    ctx = _context(tmp_path, None)
    plain = _surface(ctx, None)
    assert plain == _surface(ctx, None) and "device" not in plain.wire
    with_device = _surface(ctx, computer.device)
    offered_on = sorted(t["function"]["name"] for t in with_device.tools
                        if "device" in t["function"]["parameters"]["properties"])
    assert offered_on == ["patch", "read_file", "search_files", "terminal", "write_file"]
    assert offered(with_device, None, agent_host_summary("local")).wire == plain.wire
    prop = device_property(computer.device, "Linux 6.1")
    assert prop["enum"] == ["agent", "user"] and "(Linux 6.1 (test), via the Hermes Desktop app" in prop["description"]
    result = _caller(ctx, with_device)("terminal", command="true", device="user")
    assert result == {"error": "device=\"user\" is not available for terminal in this session: no computer of the "
                               "user's is connected to it. Use device=\"agent\"."}


def test_a_background_command_keeps_its_once_grant_for_its_polls(tmp_path: Path, computer: Computer) -> None:
    """main a8d15754bc: a device job the terminal promoted to the background keeps its Allow-once grant."""
    ctx = _context(tmp_path, computer)
    call = _caller(ctx, _surface(ctx, computer.device))
    started = call("terminal", command="echo started; sleep 0.2; echo done", background=True, device="user")
    assert "device.release" not in computer.methods() and computer.minted
    waited = call("process_manage", action="wait", session_id=started["session_id"], timeout=30)
    assert "done" in waited["output"] and waited["exit_code"] == 0
    assert computer.methods().count("device.authorize") == 1
    close(ctx.state)


def test_an_interrupted_call_never_sends_its_command(tmp_path: Path, computer: Computer) -> None:
    """main 06b9904d6d: a stopped command is never sent late."""
    cancel = Cancel()
    ctx = _context(tmp_path, computer)
    ctx = ToolContext(ctx.home, ctx.cwd, ctx.environ, ctx.config, ctx.session_id, ctx.platform, ctx.state,
                      cancel=cancel, user_device=computer, device_dispatch=run_on_device)

    def authorize(params: Mapping[str, Any]) -> Mapping[str, Any]:
        cancel.set()  # the person stopped the turn while the card was up, then allowed it
        computer.minted.add("late")
        return {"grant": "late", "scope": "once"}

    computer.authorize = authorize
    dispatch.run(ToolCall("1", "terminal", json.dumps({"command": "touch late", "device": "user"})),
                 _surface(ctx, computer.device), ctx)
    assert "device.exec" not in computer.methods() and not (computer.root / "late").exists()
    close(ctx.state)


def test_without_a_device_dispatcher_a_user_call_is_refused_and_an_agent_call_runs_here(
        tmp_path: Path, computer: Computer) -> None:
    """A context the conversation's assembly did not build (no `device_dispatch`) never runs a device="user" call on
    this host; device="agent" runs here with the argument dropped, as `main`'s dispatch strips it."""
    ctx = replace(_context(tmp_path, computer), device_dispatch=None)
    call = _caller(ctx, _surface(ctx, computer.device))
    refused = call("write_file", path="notes.txt", content="hello\n", device="user")
    assert refused == {"error": "device=\"user\" is not available for write_file in this session: no computer of "
                                "the user's is connected to it. Use device=\"agent\"."}
    assert computer.sent == [] and not (ctx.cwd / "notes.txt").exists() and not (computer.root / "notes.txt").exists()
    assert call("write_file", path="here.txt", content="hi\n", device="agent")["bytes_written"] == 3
    assert (ctx.cwd / "here.txt").read_text() == "hi\n" and computer.sent == []
    close(ctx.state)


def test_host_secrets_never_ride_a_device_exec(tmp_path: Path, computer: Computer) -> None:
    """main 4d8de9a8a5: this host's credentials belong to this machine, never the user's computer."""
    ctx = _context(tmp_path, computer, OPENAI_API_KEY="sk-host-secret-123", SUDO_PASSWORD="hunter2")
    call = _caller(ctx, _surface(ctx, computer.device))
    assert call("terminal", command="echo ${OPENAI_API_KEY:-unset}", device="user")["output"].strip() == "unset"
    call("terminal", command="sudo -k; echo done", device="user")   # this host's SUDO_PASSWORD stays here (main)
    sent = json.dumps(computer.sent)
    assert "sk-host-secret-123" not in sent and "hunter2" not in sent and "-S -p" not in sent
    close(ctx.state)


def test_the_consent_card_gets_the_whole_action(tmp_path: Path, computer: Computer) -> None:
    """main 0258c683a0 (the card gets the full content, up to 1,000,000 chars) and 3c7f8fb421 (a V4A patch sent
    without `mode` is shown as the patch)."""
    computer.authorize = lambda params: {"denied": True}
    ctx = _context(tmp_path, computer)
    call = _caller(ctx, _surface(ctx, computer.device))
    big = "x" * 1_200_000
    call("write_file", path="big.txt", content=big, device="user")
    detail = computer.sent[-1][1]["detail"]
    assert len(detail) <= 1_000_000 and detail.startswith("x" * 999_000)
    assert detail.endswith("(200080 more characters not shown)")
    body = "*** Begin Patch\n*** Update File: a.txt\n-old\n+new\n*** End Patch"
    call("patch", patch=body, device="user")
    assert {k: computer.sent[-1][1][k] for k in ("summary", "detail")} == {"summary": "Apply a patch", "detail": body}
    call("patch", path="a.txt", old_string="old", new_string="new", device="user")
    assert computer.sent[-1][1]["summary"] == "Edit a.txt"
    assert computer.sent[-1][1]["detail"] == "--- replace ---\nold\n--- with ---\nnew"


def test_a_sandboxed_agent_still_asks_before_a_dangerous_command_on_the_users_computer(
        tmp_path: Path, computer: Computer) -> None:
    """The agent's docker sandbox clears dangerous commands for itself; the user's computer is no sandbox, so the
    approval gate holds there (main: "the backend's own command approvals still apply")."""
    (computer.root / "keep").mkdir()
    ctx = _context(tmp_path, computer, TERMINAL_ENV="docker")
    ctx = ToolContext(ctx.home, ctx.cwd, ctx.environ, ctx.config, ctx.session_id, ctx.platform, ctx.state,
                      oneshot=True, user_device=computer, device_dispatch=run_on_device)
    result = _caller(ctx, _surface(ctx, computer.device))("terminal", command=f"rm -rf {computer.root}/keep",
                                                          device="user")
    assert "device.exec" not in computer.methods() and (computer.root / "keep").is_dir()
    assert result["status"] == "blocked" and result["error"].startswith("BLOCKED: Command flagged as dangerous")


def test_a_command_that_outlasts_its_timeout_is_stopped_there(tmp_path: Path, computer: Computer) -> None:
    """A sent exec the app never answers may still be running on the user's computer: at its timeout it is cancelled
    there (the same exec id) and reported as timed out, never as "did not run"."""
    ctx = _context(tmp_path, computer)
    result = _caller(ctx, _surface(ctx, computer.device))("terminal", command="hang-forever", timeout=1,
                                                          device="user")
    assert result["exit_code"] == 124 and "timed out after 1s" in result["output"]
    sent = {method: params for method, params in computer.sent}
    assert sent["device.cancel"]["exec_id"] == sent["device.exec"]["exec_id"]
    close(ctx.state)
