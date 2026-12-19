"""`/agents` (`/tasks`) in a chat: what runs on this gateway now (`main`'s gateway `_handle_agents_command`): the
conversations with a turn running, the background processes they started, the side jobs (`/btw`, `/bg`) and the
background delegations, each list capped at ten rows."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Protocol

from hermes.core.units import Seconds
from hermes.slash.reply import Call, Host, Reply

_CAP = 10        # `main`'s `_LIST_CAP`


@dataclass(frozen=True, slots=True)
class Running:
    """A conversation with a turn running (or about to start)."""

    key: str
    elapsed: Seconds        # since the turn started
    session_id: str
    model: str
    starting: bool
    here: bool              # the chat that asked


@dataclass(frozen=True, slots=True)
class Started:
    """A background process still running."""

    id: str
    uptime: Seconds
    command: str


@dataclass(frozen=True, slots=True)
class Helper:
    """One child of a background delegation, as it works now."""

    calls: int
    tool: str | None        # the tool it runs now; None between model calls


@dataclass(frozen=True, slots=True)
class Delegated:
    """A background delegation still at work."""

    id: str
    status: str
    goal: str
    children: tuple[Helper, ...]


@dataclass(frozen=True, slots=True)
class Activity:
    running: tuple[Running, ...]
    processes: tuple[Started, ...]
    jobs: int
    delegations: tuple[Delegated, ...]


class Watches(Host, Protocol):
    def activity(self) -> Activity:
        """What runs on this server now, the asking conversation marked."""
        ...


def agents_chat(call: Call[Watches]) -> Reply:
    t, now = call.host.strings, call.host.activity()
    running = sorted(now.running, key=lambda row: row.elapsed, reverse=True)

    def agent(place: int, row: Running) -> list[str]:
        state = t("gateway.agents.state_starting" if row.starting else "gateway.agents.state_running")
        session = f" · `{row.session_id}`" if row.session_id else ""
        model = f" · `{row.model}`" if row.model else ""
        here = t("gateway.agents.this_chat") if row.here else ""
        return [f"{place}. `{row.key}` · {state} · {uptime(row.elapsed)}{session}{model}{here}"]

    def process(row: Started) -> list[str]:
        return [f"- `{row.id}` · {uptime(row.uptime)} · `{_clip(' '.join(row.command.split()), 90)}`"]

    def delegation(row: Delegated) -> list[str]:
        goal = _clip(" ".join(row.goal.split()), 70)
        lines = [f"- `{row.id}` · {row.status}" + (f" · {goal}" if goal else "")]
        for place, child in enumerate(row.children, 1):
            doing = f"`{child.tool}`" if child.tool else t("gateway.agents.between_turns")
            lines.append(t("gateway.agents.child_row", index=place, calls=child.calls, doing=doing))
        return lines

    lines = [t("gateway.agents.header"), "", t("gateway.agents.active_agents", count=len(running))]
    lines += _capped(list(enumerate(running, 1)), lambda pair: agent(*pair), call)
    lines += ["", t("gateway.agents.running_processes", count=len(now.processes))]
    lines += _capped(list(now.processes), process, call)
    lines += ["", t("gateway.agents.async_jobs", count=now.jobs)]
    if now.delegations:
        lines += ["", t("gateway.agents.background_delegations", count=len(now.delegations))]
        lines += _capped(list(now.delegations), delegation, call)
    if not (running or now.processes or now.jobs or now.delegations):
        lines += ["", t("gateway.agents.none")]
    return Reply.say("\n".join(lines))


def _capped[T](items: Sequence[T], render: Callable[[T], list[str]], call: Call[Watches]) -> list[str]:
    lines = [line for item in items[:_CAP] for line in render(item)]
    if len(items) > _CAP:
        lines.append(call.host.strings("gateway.agents.more", count=len(items) - _CAP))
    return lines


def uptime(seconds: Seconds) -> str:
    """`main`'s `format_uptime_short`: `42s`, `3m 5s`, `2h 10m`."""
    s = max(0, int(seconds))
    if s < 60:
        return f"{s}s"
    minutes, s = divmod(s, 60)
    if minutes < 60:
        return f"{minutes}m {s}s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes}m"


def _clip(text: str, limit: int) -> str:
    return text[:limit - 3] + "..." if len(text) > limit else text
