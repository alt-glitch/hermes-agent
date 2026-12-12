"""Private Screen: its owner may watch, take over and hand back. No ambient display is touched."""

import asyncio
import base64
import importlib.util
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
from tests.integration.test_tools_computer_use import RUNTIME
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosedError, InvalidStatus
from websockets.typing import Subprotocol

from hermes.core.config.store import Config
from hermes.core.home import Home
from hermes.rpc import assembly
from hermes.rpc.display_types import DisplayChange, DisplayEvent, DisplayInput, DisplayPaste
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
    environ = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "DISPLAY": ":not-the-users-display",
               "HERMES_RUNTIME_DIR": os.environ.get("HERMES_RUNTIME_DIR", str(RUNTIME))}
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


@pytest.mark.skipif(sys.platform != "linux" or not shutil.which("Xvfb"), reason="needs private Xvfb")
def test_opt_in_is_headless_only_and_survives_passive_reads_without_starting(tmp_path: Path) -> None:
    home = Home.at(tmp_path)
    ctx = ToolContext(home, tmp_path, {}, Config({}), "private", "desktop", ConversationState())
    with closing(assembly.start(home)) as app, closing(assembly.start(Home.at(tmp_path / "peer"))) as sibling:
        viewer, peer = _desktop(app), _desktop(sibling)
        assert not display.status(viewer, Empty()).running and not display.status(peer, Empty()).running
        config = Config({"bot_desktop": {"auto_start": True, "geometry": "420x360", "min_free_memory_mb": 0,
                                         "idle_stop_minutes": 0}})
        automatic = replace(ctx, config=config)
        for inactive in (ctx, replace(automatic, environ={"DISPLAY": ":unused"}),
                         replace(automatic, environ={"WAYLAND_DISPLAY": "unused"})):
            with agent_action(inactive, "computer_use") as plain:
                assert plain is inactive
        headed = replace(automatic, config=Config({**config.to_dict(), "browser": {"headed": True}}))
        external = replace(headed, environ={"BU_CDP_URL": "https://example.invalid"})
        with pytest.raises(DisplayError, match="new local browser"), agent_action(external, "browser_exec"):
            pytest.fail("a private Screen was started for an incompatible browser")
        assert not display.frame(viewer, Empty()).status.running
        with agent_action(automatic, "computer_use") as private:
            assert private.environ.get("DISPLAY")
            started = display.status(viewer, Empty())
            assert started.running and started.width == 420 and started.height == 360
            assert not display.status(peer, Empty()).running
            assert display.frame(viewer, Empty()).jpeg
            display.detach(viewer, Empty())
            assert display.status(viewer, Empty()) == started
        second = replace(automatic, state=ConversationState())
        with agent_action(second, "computer_use") as same:
            assert same.environ["DISPLAY"] == private.environ["DISPLAY"]
        frame = display.frame(viewer, Empty())
        display.acquire(viewer, DisplayChange(generation=frame.status.generation))
        display.detach(viewer, Empty())
        assert display.status(viewer, Empty()).control == "agent"
        automatic.state.close()
        assert display.status(viewer, Empty()).running
        second.state.close()
        assert not display.status(viewer, Empty()).running


@pytest.mark.skipif(sys.platform != "linux" or not shutil.which("Xvfb"), reason="needs private Xvfb")
def test_idle_stop_leaves_in_flight_actions_alone_then_restarts_a_fresh_display(tmp_path: Path) -> None:
    home = Home.at(tmp_path)
    config = Config({"bot_desktop": {"auto_start": True, "geometry": "420x360", "min_free_memory_mb": 0,
                                     "idle_stop_minutes": 0.002}})
    ctx = ToolContext(home, tmp_path, {}, config, "private", "desktop", ConversationState())
    with closing(assembly.start(home)) as app, closing(ctx.state):
        viewer = _desktop(app)
        with agent_action(ctx, "computer_use") as first:
            opened = display.status(viewer, Empty())
            assert opened.running
            time.sleep(0.3)
            assert display.status(viewer, Empty()) == opened
        deadline = time.monotonic() + 3
        while display.status(viewer, Empty()).running:
            assert time.monotonic() < deadline
            time.sleep(0.02)
        assert not Path(first.environ["HOME"]).exists()
        next_owner = replace(ctx, state=ConversationState())
        with agent_action(next_owner, "computer_use") as next_call:
            assert next_call.environ["HOME"] != first.environ["HOME"]
            current = display.status(viewer, Empty())
            assert current.running and current.generation != opened.generation
        next_owner.state.close()
        assert not display.status(viewer, Empty()).running, "an expired owner kept the replacement alive"
        with agent_action(ctx, "computer_use"):
            current = display.frame(viewer, Empty()).status
        display.acquire(viewer, DisplayChange(generation=current.generation))
        time.sleep(0.3)
        assert display.status(viewer, Empty()).control == "self"

@pytest.mark.skipif(sys.platform != "linux" or not shutil.which("Xvfb"), reason="needs private Xvfb")
def test_idle_deadline_handles_legacy_disabled_and_malformed_values() -> None:
    for minutes, expected in [(0, 0), (-1, 0), (float("inf"), 0), (float("nan"), 0), (1e308, 0),
                              (None, 1800), ("bad", 1800), ("2.5", 150)]:
        config = Config({"bot_desktop": {"idle_stop_minutes": minutes, "min_free_memory_mb": 0}})
        assert options(config, {})[2] == expected


@pytest.mark.skipif(sys.platform != "linux" or not shutil.which("Xvfb"), reason="needs private Xvfb")
def test_automatic_screen_starts_only_for_a_headed_local_browser(tmp_path: Path) -> None:
    home = Home.at(tmp_path)
    settings = {"bot_desktop": {"auto_start": True, "geometry": "420x360", "min_free_memory_mb": 0}}
    ctx = ToolContext(home, tmp_path, {}, Config(settings), "private", "desktop", ConversationState())
    with closing(assembly.start(home)) as app, closing(ctx.state):
        viewer = _desktop(app)
        for browser in ({}, {"headed": False}, {"headed": True, "engine": "lightpanda"}):
            plain = replace(ctx, config=Config({**settings, "browser": browser}))
            with agent_action(plain, "browser_exec") as headless:
                assert headless is plain
            assert not display.status(viewer, Empty()).running
        headed = replace(ctx, config=Config({**settings, "browser": {"headed": True}}))
        with agent_action(headed, "browser_exec") as private:
            assert private.environ["DISPLAY"] and display.status(viewer, Empty()).running

@pytest.mark.skipif(sys.platform != "linux" or not shutil.which("Xvfb") or not importlib.util.find_spec("_tkinter"),
                    reason="needs private Xvfb and Tk clipboard support")
def test_explicit_paste_is_private_scoped_to_the_current_lease_and_cleared_on_release(tmp_path: Path) -> None:
    (tmp_path / "config.yaml").write_text("bot_desktop:\n  geometry: 640x480\n  min_free_memory_mb: 0\n")
    with closing(assembly.start(Home.at(tmp_path))) as app:
        first, other = _desktop(app), _desktop(app)
        opened = display.start(first, Empty())
        display.frame(other, Empty())
        payload = "private 🪴 日本語" * 1000
        paste = DisplayPaste(generation=opened.generation, text=payload)
        assert payload not in repr(paste)
        with pytest.raises(Fail, match="Take control"):
            display.paste(first, paste)
        held = display.acquire(first, DisplayChange(generation=opened.generation))
        paste = replace(paste, generation=held.generation)
        with pytest.raises(Fail, match="Another viewer"):
            display.paste(other, paste)
        for invalid in ("", "\0", "📎" * 65537, "\ud800"):
            with pytest.raises(Fail, match="Paste"):
                display.paste(first, replace(paste, text=invalid))
        assert app.services.screen and app.services.screen.process
        env = app.services.screen.process.environment
        ready = Path(env["HOME"]) / "ready"
        client = """from pathlib import Path
from tkinter import Entry, Tk
root = Tk()
entry = Entry(root)
entry.pack()
root.update()
entry.focus_force()
root.update()
Path.home().joinpath("ready").touch()
def check():
    if entry.get() == "private 🪴 日本語" * 1000:
        root.destroy()
    else:
        root.after(20, check)
check()
root.mainloop()
"""
        with subprocess.Popen([sys.executable, "-I", "-c", client], env=env) as window:
            try:
                deadline = time.monotonic() + 5
                while not ready.exists():
                    assert time.monotonic() < deadline and window.poll() is None
                    time.sleep(0.02)
                assert display.paste(first, paste).ok
                assert window.wait(timeout=5) == 0
            finally:
                window.terminate()
        returned = display.release(first, DisplayChange(generation=held.generation))
        display.acquire(other, DisplayChange(generation=returned.generation))
        with pytest.raises(Fail, match="Screen changed"):
            display.paste(first, paste)
        empty = """from tkinter import Tk, TclError
root = Tk()
try:
    assert not root.clipboard_get()
except TclError:
    pass
"""
        subprocess.run([sys.executable, "-I", "-c", empty], env=env, check=True, timeout=5)


@pytest.mark.skipif(sys.platform != "linux" or not shutil.which("Xvfb"), reason="needs private Xvfb")
def test_thumbnail_cannot_acquire_a_lease_extend_idle_or_follow_a_handoff(tmp_path: Path) -> None:
    from PIL import Image

    with closing(assembly.start(Home.at(tmp_path))) as app:
        viewer, sidebar = _desktop(app), _desktop(app)
        stopped = DisplayChange(generation=display.status(viewer, Empty()).generation)
        assert display.thumbnail(sidebar, stopped).jpeg is None
        running = DisplayChange(generation=display.start(viewer, Empty()).generation)
        private = app.services.screen
        assert private and private.process
        deadline = private._last
        with pytest.raises(Fail, match="authenticated gateway"):
            display.thumbnail(_desktop(app, local=False), running)
        picture = display.thumbnail(sidebar, running)
        assert picture.jpeg and picture.status.control == "agent"
        with Image.open(io.BytesIO(base64.b64decode(picture.jpeg, validate=True))) as image:
            assert image.width <= 320 and image.height <= 240 and image.format == "JPEG"
        assert private._last == deadline
        assert private.viewers == {viewer.connection}
        with pytest.raises(Fail, match="Screen changed"):
            display.acquire(sidebar, running)
        lease = DisplayChange(generation=display.acquire(viewer, running).generation)
        assert display.thumbnail(viewer, lease).jpeg is None
        assert display.thumbnail(sidebar, running).jpeg is None
        assert display.thumbnail(sidebar, lease).jpeg is None
        resumed = DisplayChange(generation=display.release(viewer, lease).generation)
        assert display.thumbnail(sidebar, running).jpeg is None
        assert display.thumbnail(sidebar, resumed).jpeg
        display.detach(viewer, Empty())
        assert display.thumbnail(sidebar, resumed).jpeg is None
        assert private.process is None


@pytest.mark.skipif(sys.platform == "win32", reason="renames a directory with open SQLite handles")
def test_first_screen_read_rejects_a_reused_profile_folder(tmp_path: Path) -> None:
    folder = tmp_path / "profile"
    with closing(assembly.start(Home.at(folder))) as old:
        folder.rename(tmp_path / "retired")
        folder.mkdir()
        with pytest.raises(Fail, match="profile folder changed"):
            display.status(_desktop(old), Empty())
        assert old.services.screen is None


@pytest.mark.skipif(sys.platform != "linux" or not shutil.which("Xvfb"), reason="needs private Xvfb")
@pytest.mark.parametrize("handoff", ["marker", "rename"])
def test_viewers_and_agent_lose_the_private_display_on_profile_handoff(tmp_path: Path, handoff: str) -> None:
    folder = tmp_path / "profile"
    folder.mkdir()
    (folder / "config.yaml").write_text("bot_desktop:\n  geometry: 640x480\n  min_free_memory_mb: 0\n")
    home = Home.at(folder)
    ctx = ToolContext(home=home, cwd=folder, environ={}, config=Config({}), session_id="old", platform="desktop",
                      state=ConversationState())
    with closing(assembly.start(home)) as app, closing(ctx.state):
        viewer = _desktop(app)
        opened = display.start(viewer, Empty())
        assert app.services.screen and app.services.screen.process
        process = app.services.screen.process
        with agent_action(ctx, "computer_use") as target:
            assert target.environ["DISPLAY"] == process.environment["DISPLAY"]
        if handoff == "marker":
            marker = folder / "profiles_run_elsewhere/default.json"
            marker.parent.mkdir()
            marker.write_text("{}")
            reason = "runs elsewhere"
        else:
            folder.rename(tmp_path / "retired")
            folder.mkdir()
            reason = "profile folder changed"
            with closing(assembly.start(Home.at(folder))) as new:
                status = display.status(_desktop(new), Empty())
                assert not status.running and status.generation != opened.generation
        with pytest.raises(Fail, match=reason):
            display.frame(viewer, Empty())
        with pytest.raises(Fail, match=reason):
            display.thumbnail(viewer, DisplayChange(generation=opened.generation))
        assert process.worker.poll() is not None
        with pytest.raises(DisplayError, match=reason), agent_action(ctx, "computer_use"):
            pytest.fail("old tools should not follow the replacement")


@pytest.mark.skipif(sys.platform != "linux" or not shutil.which("Xvfb"), reason="needs private Xvfb")
@pytest.mark.parametrize("memory", [False, True])
def test_a_boolean_cannot_silently_disable_screen_memory_limits(memory: bool) -> None:
    with pytest.raises(DisplayError, match="min_free_memory_mb"):
        options(Config({"bot_desktop": {"min_free_memory_mb": memory}}), {})


@pytest.mark.skipif(sys.platform != "linux" or not shutil.which("Xvfb"), reason="needs private Xvfb")
def test_before_start_screen_reports_memory_pressure_and_rechecks_when_joining(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    files = {
        "/proc/meminfo": "MemAvailable: 3145728 kB\nMemTotal: 4194304 kB\n",
        "/sys/fs/cgroup/memory.max": str(2048 << 20),
        "/sys/fs/cgroup/memory.current": str(1300 << 20),
        "/sys/fs/cgroup/memory.stat": f"inactive_file {152 << 20}\n",
    }
    real = Path.read_text

    def read(path: Path, *args, **kwargs):
        return files[str(path)] if str(path) in files else real(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read)
    (tmp_path / "config.yaml").write_text("bot_desktop:\n  geometry: 640x480\n  min_free_memory_mb: '1536'\n")
    with closing(assembly.start(Home.at(tmp_path))) as app:
        viewer = _desktop(app)
        stopped = display.status(viewer, Empty())
        assert stopped.blocker and "900 MB" in stopped.blocker and "1536 MB" in stopped.blocker
        assert (stopped.memory_available_mb, stopped.memory_limit_mb) == (900, 2048)
        assert display.frame(viewer, Empty()).status.blocker == stopped.blocker
        with pytest.raises(Fail, match="900 MB"):
            display.start(viewer, Empty())
        assert app.services.screen and not app.services.screen.process
        files["/sys/fs/cgroup/memory.current"] = str(664 << 20)
        ready = display.status(viewer, Empty())
        assert ready.blocker is None and ready.memory_available_mb == 1536
        running = display.start(viewer, Empty())
        files["/sys/fs/cgroup/memory.current"] = str(2020 << 20)
        assert display.status(viewer, Empty()).blocker is None
        assert display.start(_desktop(app), Empty()).generation == running.generation
        after = display.stop(viewer, DisplayChange(generation=running.generation))
        assert after.blocker and "1536 MB" in after.blocker and "180 MB" in after.blocker
        assert (after.memory_available_mb, after.memory_limit_mb) == (180, 2048)
        assert display.frame(viewer, Empty()).status == after


def test_screen_memory_bounds_include_only_the_working_set(tmp_path: Path) -> None:
    from hermes.tools.desktop.screen import Memory, memory

    host, groups = tmp_path / "meminfo", tmp_path / "cgroup"
    assert memory(host, groups) == Memory(None, None)
    host.write_text("MemAvailable: 1048576 kB\nMemTotal: 4194304 kB\n")
    group = groups / "memory"
    group.mkdir(parents=True)
    (group / "memory.limit_in_bytes").write_text(str(1 << 62))
    (group / "memory.usage_in_bytes").write_text(str(2400 << 20))
    assert memory(host, groups) == Memory(1024, 4096)
    (group / "memory.limit_in_bytes").write_text(str(2048 << 20))
    assert memory(host, groups) == Memory(0, 2048)
    (group / "memory.stat").write_text(f"total_inactive_file {512 << 20}\n")
    assert memory(host, groups) == Memory(160, 2048)
    (groups / "memory.max").write_text("max")
    (groups / "memory.current").write_text(str(1900 << 20))
    assert memory(host, groups) == Memory(1024, 4096)
    (groups / "memory.max").write_text(str(4096 << 20))
    assert memory(host, groups) == Memory(1024, 4096)


@pytest.mark.skipif(sys.platform != "linux" or not shutil.which("Xvfb"), reason="needs private Xvfb")
def test_the_private_worker_cannot_publish_a_different_display(monkeypatch: pytest.MonkeyPatch) -> None:
    from hermes.tools.desktop.screen.process import Process

    receive = Process._reply
    workers: list[Process] = []

    def substitute(process: Process) -> str:
        workers.append(process)
        actual = receive(process)
        assert actual.startswith(":")
        return ":10001" if actual == ":10000" else ":10000"

    monkeypatch.setattr(Process, "_reply", substitute)
    with pytest.raises(DisplayError, match="private display"), closing(Process(420, 360)):
        pytest.fail("a mismatched display address reached the profile")
    assert len(workers) == 1 and workers[0].worker.poll() is not None and not workers[0].root.exists()
