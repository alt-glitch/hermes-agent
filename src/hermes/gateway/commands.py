"""The `hermes gateway ...` commands this package answers; the cli table's rows name these.

- `run`: the gateway in the foreground (`_serve.run`); exits 0, 1, 75 or 78.
- `status`: whether this profile's gateway runs, from its lock and state file.
- `stop`: signal this profile's running gateway to stop (SIGTERM) and wait for it.
"""
from __future__ import annotations

import sys
import time
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from collections.abc import Mapping

    from hermes.core.home import Home
    from hermes.core.proc import ProcessId


class Invocation(Protocol):
    @property
    def home(self) -> Home: ...

    @property
    def environ(self) -> Mapping[str, str]: ...

    @property
    def args(self) -> Any: ...


def run(ctx: Invocation) -> int:
    from hermes.gateway._serve import Options
    from hermes.gateway._serve import run as serve

    args = ctx.args
    options = Options(replace=bool(getattr(args, "replace", False)), verbosity=int(getattr(args, "verbose", 0) or 0),
                      quiet=bool(getattr(args, "quiet", False)))
    return serve(ctx.home, ctx.environ, options)


def running(home: Home) -> ProcessId | None:
    """The live gateway of *home*, judged by its lock (never by a pid file alone)."""
    from hermes.core.proc import Lease, acquire

    held = acquire(home.path / "gateway.lock", timeout=5)
    if isinstance(held, Lease):
        held.release()
        return None
    return held.record.owner if held.record is not None else None


def status(ctx: Invocation) -> int:
    owner = running(ctx.home)
    if owner is None:
        sys.stdout.write("✗ Gateway is not running\n\nTo start:\n"
                         "  hermes gateway run      # Run in foreground\n"
                         "  tmux new -s hermes 'hermes gateway run'         # persistent via tmux\n"
                         "  nohup hermes gateway run > ~/.hermes/logs/gateway.log 2>&1 &  # background\n")
        return 0
    sys.stdout.write(f"✓ Gateway is running (PID: {owner.pid})\n  (Running manually, not as a system service)\n")
    return 0


def stop(ctx: Invocation) -> int:
    import signal

    from hermes.core.proc import send_signal

    owner = running(ctx.home)
    if owner is None:
        sys.stdout.write("✗ No gateway running for this profile\n")
        return 0
    from hermes.gateway._serve import planned_stop

    planned_stop(ctx.home, owner.pid)
    send_signal(owner, signal.SIGTERM)
    deadline = time.monotonic() + 70
    while time.monotonic() < deadline and running(ctx.home) is not None:
        time.sleep(0.1)
    if running(ctx.home) is not None:
        sys.stdout.write(f"✗ Gateway (PID {owner.pid}) did not stop\n")
        return 1
    sys.stdout.write("✓ Stopped gateway for this profile\n")
    return 0
