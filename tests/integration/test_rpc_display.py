"""Private Screen: its owner may watch, take over and hand back. No ambient display is touched."""

import asyncio
import base64
import io
import json
import os
import shutil
import subprocess
import sys
import time
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosedError, InvalidStatus
from websockets.typing import Subprotocol

from hermes.core.config.store import Config
from hermes.core.home import Home
from hermes.rpc import assembly
from hermes.rpc.display_types import DisplayChange, DisplayEvent, DisplayInput
from hermes.rpc.handlers import display
from hermes.rpc.methods import Empty
from hermes.rpc.server import Call, Connection, Dispatcher, Fail
from hermes.rpc.transport import websocket
from hermes.tools import ConversationState, ToolContext
from hermes.tools.desktop.screen import DisplayError, agent_action, options


def _desktop(app: assembly.App, *, local: bool = True) -> Call[assembly.Services]:
    conn = Connection(send=lambda _: None, authenticated_socket=True, client="desktop", loopback=local)
    conn.advertise(("preview.open",))
    return Call(conn, app.services)


def test_display_checks_authentication_transport_and_sandbox_placement(tmp_path: Path) -> None:
    with closing(assembly.start(Home.at(tmp_path))) as app:
        claimed = Connection(send=lambda _: None, client="desktop", loopback=True)
        claimed.advertise(("preview.open",))
        for caller in (_desktop(app, local=False), Call(Connection(send=lambda _: None), app.services),
                       Call(claimed, app.services)):
            with pytest.raises(Fail, match="authenticated gateway"):
                display.start(caller, Empty())
        assert app.services.screen is None
        remote = Connection(send=lambda _: None, authenticated_socket=True, client="remote", loopback=True)
        assert not display.status(Call(remote, app.services), Empty()).running
        assert remote.desktop is None
        app.dispatcher.closed(remote)
        with pytest.raises(Fail, match="disconnected"):
            display.start(Call(remote, app.services), Empty())
        local = _desktop(app)
        assert not display.status(local, Empty()).running
        assert display.frame(local, Empty()).jpeg is None
        (tmp_path / "config.yaml").write_text("terminal:\n  backend: ssh\nbot_desktop:\n  placement: terminal\n")
        with pytest.raises(Fail, match="inside the sandbox"):
            display.start(local, Empty())
        with pytest.raises(DisplayError, match="inside the sandbox"):
            options(Config({}), {"TERMINAL_ENV": "docker"})
        assert not display.status(local, Empty()).running


@pytest.mark.parametrize("tool", ["browser_exec", "computer_use"])
def test_unopened_screen_never_substitutes_a_host_for_the_terminal_sandbox(tmp_path: Path, tool: str) -> None:
    ctx = ToolContext(home=Home.at(tmp_path), cwd=tmp_path, environ={"DISPLAY": ":wrong", "TERMINAL_ENV": "docker"},
                      config=Config({}), session_id="private", platform="desktop", state=ConversationState())
    with pytest.raises(DisplayError, match="inside the sandbox"), agent_action(ctx, tool):
        pytest.fail("an unopened screen ignored the terminal sandbox")
    selected = replace(ctx, config=Config({"bot_desktop": {"placement": "gateway"}}))
    with agent_action(selected, tool) as explicit:
        assert explicit is selected
    configured = replace(ctx, environ={}, config=Config({"terminal": {"backend": "ssh"}}))
    with pytest.raises(DisplayError, match="inside the sandbox"), agent_action(configured, tool):
        pytest.fail("an unopened screen ignored the configured SSH backend")


def test_profile_grant_cannot_jump_to_a_replacement_during_handshake(tmp_path: Path) -> None:
    async def exercise(first: assembly.App, replacement: assembly.App) -> None:
        ready = asyncio.get_running_loop().create_future()
        profiles = iter((first, replacement))

        def route(name: str) -> Dispatcher[assembly.Services] | None:
            return next(profiles, replacement).dispatcher if name == "work" else None

        protocols = [Subprotocol("hermes.wire.v1"), Subprotocol("hermes.token.test")]
        hello = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "hello",
                            "params": {"protocol": 1, "client": "remote"}})
        async with asyncio.TaskGroup() as group:
            server = group.create_task(websocket.run(first.dispatcher, "127.0.0.1", 0, "test",
                                                      ready.set_result, routed=route))
            url = json.loads(await ready)["url"] + "api/ws?profile="
            with pytest.raises(InvalidStatus):
                async with connect(url + "absent", subprotocols=protocols):
                    pytest.fail("unknown profile fell back to the main gateway")
            async with connect(url + "work", subprotocols=protocols) as stale:
                with pytest.raises(ConnectionClosedError):
                    await stale.send(hello)
                    await stale.recv()
                assert stale.close_code == 1012
            async with connect(url + "work", subprotocols=protocols) as fresh:
                await fresh.send(hello)
                assert "result" in json.loads(await fresh.recv())
                await fresh.send(json.dumps({"jsonrpc": "2.0", "id": 2, "method": "display.status", "params": {}}))
                assert not json.loads(await fresh.recv())["result"]["running"]
                assert replacement.services.screen and first.services.screen is None
            server.cancel()

    with (closing(assembly.start(Home.at(tmp_path / "old"))) as old,
          closing(assembly.start(Home.at(tmp_path / "new"))) as new):
        asyncio.run(exercise(old, new))


@pytest.mark.skipif(sys.platform != "linux" or not shutil.which("Xvfb"), reason="needs private Xvfb")
def test_viewer_lease_and_input_on_a_private_display(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from PIL import Image

    monkeypatch.delenv("TERMINAL_ENV", raising=False)
    monkeypatch.setenv("DISPLAY", ":not-the-users-screen")
    (tmp_path / "config.yaml").write_text("bot_desktop:\n  geometry: 640x480\n  min_free_memory_mb: 0\n")
    home = Home.at(tmp_path)
    ctx = ToolContext(home=home, cwd=tmp_path, environ={"DISPLAY": ":wrong", "WAYLAND_DISPLAY": "wrong"},
                      config=Config({}), session_id="a", platform="desktop", state=ConversationState())
    with closing(assembly.start(home)) as app:
        first, second = _desktop(app), _desktop(app)
        opened = display.start(first, Empty())
        assert opened.running and opened.control == "agent" and (opened.width, opened.height) == (640, 480)
        assert display.start(second, Empty()) == opened
        assert app.services.screen and app.services.screen.process
        process = app.services.screen.process
        initial = DisplayChange(generation=opened.generation)
        with agent_action(ctx, "computer_use") as agent:
            assert agent.environ["DISPLAY"] == process.environment["DISPLAY"] != ":wrong"
            assert "WAYLAND_DISPLAY" not in agent.environ
            assert Path(agent.environ["XAUTHORITY"]).parent == process.root
            assert Path(agent.environ["HOME"]) == process.root
            assert os.environ["DISPLAY"] == ":not-the-users-screen"
            with pytest.raises(Fail, match="agent is using"):
                display.acquire(first, initial)
        for variable in ("BU_CDP_WS", "BU_CDP_URL", "BROWSER_CDP_URL"):
            external = replace(ctx, environ={variable: "ws://example.invalid"})
            with pytest.raises(DisplayError, match="new local browser"), agent_action(external, "browser_exec"):
                pytest.fail("the harness could attach to an external browser")
        ambient = {"BH_AGENT_WORKSPACE": "/some-other-browser", "BROWSER_USE_API_KEY": "test-only",
                   "BH_HOME": "/other", "SSH_AUTH_SOCK": "/example", "XDG_CONFIG_HOME": "/ambient"}
        config = Config({}, user={"browser": {"cloud_provider": "local"}})
        with agent_action(replace(ctx, environ=ambient, config=config), "browser_exec") as browser:
            assert not ambient.keys() & browser.environ.keys()
            assert browser.config.get("browser.headed") is True
            assert browser.environ["HOME"] == str(process.root)
        before = display.frame(second, Empty())
        assert before.jpeg
        assert Image.open(io.BytesIO(base64.b64decode(before.jpeg))).size == (640, 480)
        held = display.acquire(first, initial)
        assert held.generation != opened.generation and held.control == "self"
        current = DisplayChange(generation=held.generation)
        assert display.frame(second, Empty()).jpeg is None
        assert display.status(second, Empty()).control == "other"
        for tool in ("computer_use", "browser_screenshot"):
            with pytest.raises(DisplayError, match="viewer controls"), agent_action(ctx, tool):
                pytest.fail("agent reached the private display")
        for action in (display.acquire, display.release, display.stop):
            with pytest.raises(Fail, match="Another viewer"):
                action(second, current)
        pointer = DisplayInput(generation=held.generation, events=(DisplayEvent(x=20, y=30),))
        with pytest.raises(Fail, match="Another viewer"):
            display.send(second, pointer)
        with pytest.raises(Fail, match="Invalid display"):
            display.send(first, DisplayInput(generation=held.generation, events=(DisplayEvent(x=640, y=0),)))
        assert display.send(first, pointer).ok
        if shutil.which("xmessage"):
            _type_into_private_window(first, held.generation, process.environment)
        returned = display.release(first, current)
        assert returned.control == "agent"
        with pytest.raises(Fail, match="Screen changed"):
            display.send(first, pointer)
        display.acquire(first, DisplayChange(generation=returned.generation))
        app.dispatcher.closed(first.connection)
        end = time.monotonic() + 5
        while display.status(second, Empty()).control == "other" and time.monotonic() < end:
            time.sleep(0.01)
        assert display.status(second, Empty()).control == "agent"
        assert display.detach(second, Empty()).ok
        assert not display.status(second, Empty()).running
        assert not process.root.exists() and process.worker.poll() is not None
        with pytest.raises(DisplayError, match="private display stopped"), agent_action(ctx, "computer_use"):
            pytest.fail("stopped display fell back to the ambient seat")
        ctx.state.close()


def _type_into_private_window(viewer: Call[assembly.Services], generation: str, env: dict[str, str]) -> None:
    initial = display.frame(viewer, Empty()).jpeg
    with subprocess.Popen(["xmessage", "-geometry", "500x350+0+0", "-default", "OK", "-buttons", "OK:0",
                           "-timeout", "8", "Private display"], env=env, stderr=subprocess.DEVNULL) as window:
        try:
            deadline = time.monotonic() + 4
            while display.frame(viewer, Empty()).jpeg == initial:
                assert time.monotonic() < deadline
            keys = (DisplayEvent(x=60, y=100), DisplayEvent(key="Return", pressed=True), DisplayEvent(key="Return"))
            assert display.send(viewer, DisplayInput(generation=generation, events=keys)).ok
            assert window.wait(timeout=2) == 0
        finally:
            window.terminate()


@pytest.mark.skipif(sys.platform != "linux" or not shutil.which("Xvfb"), reason="needs private Xvfb")
def test_worker_death_releases_the_display_and_invalidates_the_lease(tmp_path: Path) -> None:
    (tmp_path / "config.yaml").write_text("bot_desktop:\n  geometry: 480x320\n  min_free_memory_mb: 0\n")
    with closing(assembly.start(Home.at(tmp_path))) as app:
        caller = _desktop(app)
        started = display.start(caller, Empty())
        held = display.acquire(caller, DisplayChange(generation=started.generation))
        assert app.services.screen and app.services.screen.process
        process = app.services.screen.process
        if not Path("/proc/self/task").is_dir():
            pytest.skip("Linux procfs is needed to verify child cleanup")
        pid = process.worker.pid
        server = Path(f"/proc/{pid}/task/{pid}/children").read_text().split()[0]
        assert Path(f"/proc/{server}/comm").read_text().strip() == "Xvfb"
        process.worker.kill()
        process.worker.wait(timeout=4)
        assert not display.status(caller, Empty()).running
        assert not process.root.exists()
        deadline = time.monotonic() + 4
        while True:
            try:
                state = Path(f"/proc/{server}/stat").read_text().split()[2]
            except FileNotFoundError:
                break
            if state == "Z":
                break
            assert time.monotonic() < deadline, "private X server outlived the worker"
            time.sleep(0.02)
        restarted = display.start(caller, Empty())
        assert restarted.running and restarted.generation != held.generation
        with pytest.raises(Fail, match="Screen changed"):
            display.stop(caller, DisplayChange(generation=held.generation))


@pytest.mark.skipif(sys.platform != "linux" or not all(map(shutil.which, ("Xvfb", "xmessage", "cua-driver"))),
                    reason="needs a private X server, X client and cua-driver")
def test_computer_tool_discovers_the_private_window_and_obeys_takeover(tmp_path: Path) -> None:
    from hermes.model import ToolCall
    from hermes.tools import SurfaceContext, build_surface
    from hermes.tools.registry import dispatch
    from hermes.tools.registry.types import Status

    home = Home.at(tmp_path)
    (tmp_path / "config.yaml").write_text("bot_desktop:\n  geometry: 640x480\n  min_free_memory_mb: 0\n")
    environ = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "DISPLAY": ":not-the-users-display"}
    ctx = ToolContext(home, tmp_path, environ, Config({}), "private", "desktop", ConversationState())
    surface = build_surface(SurfaceContext("desktop", "gpt-5", "openai", False, ctx.config, ctx.environ,
                                           enabled_toolsets=("computer_use",), assume_available=True))
    capture = ToolCall("1", "computer_use", json.dumps({"action": "list_windows"}))
    with closing(assembly.start(home)) as app, closing(ctx.state):
        viewer = _desktop(app)
        started = display.start(viewer, Empty())
        assert app.services.screen and app.services.screen.process
        process = app.services.screen.process
        with subprocess.Popen(["xmessage", "-title", "Private test", "-timeout", "15", "Private window"],
                              env=process.environment, stderr=subprocess.DEVNULL) as window:
            try:
                deadline = time.monotonic() + 8
                while True:
                    result = dispatch.run(capture, surface, ctx)
                    if "Xmessage" in result.content:
                        break
                    assert time.monotonic() < deadline, result
                    time.sleep(0.1)
                display.acquire(viewer, DisplayChange(generation=started.generation))
                result = dispatch.run(capture, surface, ctx)
                assert result.status is Status.DENIED and "viewer controls" in result.content
            finally:
                window.terminate()
