"""A Screen belongs to the authenticated gateway profile. Only its lease holder may send input."""

import base64
import json
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import asdict
from typing import TYPE_CHECKING

from hermes.core.config.store import Unreadable
from hermes.rpc import display_types as dt
from hermes.rpc import methods as m
from hermes.rpc.handlers import config_files
from hermes.rpc.server import Call, Fail, Handlers
from hermes.tools.desktop import screen

if TYPE_CHECKING:
    from hermes.rpc.assembly import Services


def register(handlers: Handlers[Services]) -> None:
    handlers.add(m.DISPLAY_STATUS)(status)
    handlers.add(m.DISPLAY_START)(start)
    handlers.add(m.DISPLAY_FRAME)(frame)
    handlers.add(m.DISPLAY_THUMBNAIL)(thumbnail)
    handlers.add(m.DISPLAY_STOP)(stop)
    handlers.add(m.DISPLAY_ACQUIRE)(acquire)
    handlers.add(m.DISPLAY_RELEASE)(release)
    handlers.add(m.DISPLAY_INPUT)(send)
    handlers.add(m.DISPLAY_PASTE)(paste)
    handlers.add(m.DISPLAY_DETACH)(detach)


@contextmanager
def _access(call: Call[Services]) -> Generator[screen.Display]:
    conn, services = call.connection, call.services
    # The socket's profile binding grants access. Loopback constrains transport,
    # never identity: an authenticated user may also reach it through a tunnel.
    if not (conn.authenticated_socket and conn.loopback):
        raise Fail("unsupported", "Screen requires an authenticated gateway on loopback or through a secure tunnel.")
    with services.screen_lock:
        if services.screen is None:
            if problem := services.profile_owner.problem():
                raise Fail("conflict", problem)
            services.screen = screen.Display.for_profile(services.profile_owner)
        display = services.screen
    with display.lock:
        with conn.lock:
            if conn.closed:
                raise Fail("conflict", "This viewer has disconnected.")
            conn.detach_screen = lambda: display.detach(conn)
        try:
            display.check_owner()
            display.reap()
            yield display
            display.check_owner()
        except Unreadable:
            raise Fail("conflict", "Check config.yaml before choosing the Screen host.") from None
        except screen.DisplayError as error:
            raise Fail("conflict", str(error)) from None
        except OSError:
            raise Fail("unsupported", "Screen stopped. Check the Linux display dependencies.") from None


def _options(call: Call[Services], resources: screen.Memory) -> tuple[int, int, float]:
    home = call.services.home
    env = config_files.environ(home)
    config = config_files.store(home).load(lookup=env.get)
    return screen.options(config, env, resources=resources)


def _status(display: screen.Display, call: Call[Services]) -> dt.DisplayStatus:
    process = display.process
    ours = display.human is call.connection
    # A running screen has already been allocated. Avoid polling procfs on every live frame.
    resources = screen.memory() if process is None else None
    blocker = None
    if resources is not None:
        try:
            _options(call, resources)
        except Unreadable:
            blocker = "Check config.yaml before choosing the Screen host."
        except screen.DisplayError as error:
            blocker = str(error)
    return dt.DisplayStatus(generation=display.generation, running=bool(process),
                            control="agent" if display.human is None else "self" if ours else "other",
                            width=process.width if process else 0, height=process.height if process else 0,
                            blocker=blocker, memory_available_mb=resources.available_mb if resources else None,
                            memory_limit_mb=resources.limit_mb if resources else None)


def status(call: Call[Services], params: m.Empty) -> dt.DisplayStatus:
    with _access(call) as display:
        return _status(display, call)


def start(call: Call[Services], params: m.Empty) -> dt.DisplayStatus:
    with _access(call) as display:
        # Recheck placement on every join. The memory gate guards only new allocations.
        resources = screen.Memory(None, None) if display.process else screen.memory()
        display.start(call.connection, *_options(call, resources))
        return _status(display, call)


def frame(call: Call[Services], params: m.Empty) -> dt.DisplayFrame:
    with _access(call) as display:
        current = _status(display, call)
        jpeg = None
        if current.running:
            display.viewers.add(call.connection)
            if current.control != "other":
                jpeg = display.send("frame")
        return dt.DisplayFrame(status=current, jpeg=jpeg)


def thumbnail(call: Call[Services], params: dt.DisplayChange) -> dt.DisplayFrame:
    """A sidebar preview never joins the viewers or shows a human-controlled display."""
    with _access(call) as display:
        current = _status(display, call)
        jpeg = None
        if current.running and current.control == "agent" and current.generation == params.generation:
            jpeg = display.send("thumbnail")
        return dt.DisplayFrame(status=current, jpeg=jpeg)


def stop(call: Call[Services], params: dt.DisplayChange) -> dt.DisplayStatus:
    with _access(call) as display:
        display.check(params.generation, call.connection)
        display.stop()
        return _status(display, call)


def acquire(call: Call[Services], params: dt.DisplayChange) -> dt.DisplayStatus:
    with _access(call) as display:
        display.check(params.generation, call.connection)
        display.control(call.connection, True)
        return _status(display, call)


def release(call: Call[Services], params: dt.DisplayChange) -> dt.DisplayStatus:
    with _access(call) as display:
        display.check(params.generation, call.connection)
        display.control(call.connection, False)
        return _status(display, call)


def send(call: Call[Services], params: dt.DisplayInput) -> m.Ok:
    with _access(call) as display:
        process = display.check(params.generation, call.connection)
        if display.human is not call.connection:
            raise Fail("conflict", "Take control of this display first.")
        if not 1 <= len(params.events) <= 24:
            raise Fail("invalid_params", "Send 1 to 24 input events.")
        for event in params.events:
            if (not 0 <= event.x < process.width or not 0 <= event.y < process.height
                    or not 0 <= event.buttons <= 7 or abs(event.scroll) > 1
                    or len(event.key) > 32 or not event.key.isascii() or not event.key.isprintable()):
                raise Fail("invalid_params", "Invalid display input.")
        display.send(json.dumps([asdict(event) for event in params.events], separators=(",", ":")))
        return m.Ok()


def detach(call: Call[Services], params: m.Empty) -> m.Ok:
    with _access(call) as display:
        display.detach(call.connection)
        return m.Ok()


def paste(call: Call[Services], params: dt.DisplayPaste) -> m.Ok:
    with _access(call) as display:
        display.check(params.generation, call.connection)
        if display.human is not call.connection:
            raise Fail("conflict", "Take control of this display first.")
        try:
            data = params.text.encode("utf-8")
        except UnicodeEncodeError:
            raise Fail("invalid_params", "Paste requires valid Unicode text.") from None
        if not data or b"\0" in data or len(data) > 256 * 1024:
            raise Fail("invalid_params", "Paste plain text up to 256 KiB.")
        if display.send("paste " + base64.b64encode(data).decode("ascii")) != "ok":
            raise Fail("unsupported", "Pasting on this private display requires Tk on the gateway.")
        return m.Ok()
