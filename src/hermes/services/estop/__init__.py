"""`hermes pause` and `hermes resume`: the emergency stop for new work.

The sentinel and its reader live in `hermes.core.estop` (`Estop`, `Paused`, `paused_reply`, `Gate`), below
every package that must honour it.

Who honours it: the cron scheduler before each tick claims work, the kanban dispatcher before it
spawns, the gateway before it starts a new turn (slash commands and replies to running work pass),
a fired cron webhook (503). Work already running is never stopped.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol

from hermes.core.estop import Estop

if TYPE_CHECKING:
    from hermes.core.home import Home

HELD = (
    "    Cron dispatch, kanban dispatch, and new gateway turns (messaging and interactive\n"
    "    CLI, TUI and Desktop turns alike) are on hold. In-flight work keeps running.\n"
    "    Run `hermes resume` to lift the pause."
)


class Invocation(Protocol):
    @property
    def home(self) -> Home: ...

    @property
    def args(self) -> Any: ...


def pause_command(ctx: Invocation) -> int:
    """`hermes pause [--reason TEXT]`."""
    estop = Estop.of(ctx.home)
    already = estop.paused()
    path = estop.engage(getattr(ctx.args, "reason", None))
    state = estop.state()
    detail = f" — reason: {state.reason}" if state is not None and state.reason else ""
    print(f"⏸️  {'Still paused' if already else 'Hermes paused'}{detail}")
    print(f"    sentinel: {path}")
    print(HELD)
    return 0


def resume_command(ctx: Invocation) -> int:
    """`hermes resume`."""
    estop = Estop.of(ctx.home)
    if estop.lift():
        print("▶️  Hermes resumed — dispatch picks up on the next tick.")
    else:
        print(f"Hermes is not paused (no sentinel at {estop.sentinel}).")
    return 0


__all__ = ["Invocation", "pause_command", "resume_command"]
