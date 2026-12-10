"""Discord's application (slash) commands: what is registered, and what an invocation says.

The gateway hands its command menu (`Command(name, description)`); each becomes a global chat-input
command. A command `main` registered natively keeps `main`'s shape (its description, its named
options and their choices, from the `platform.discord.command.*` locale texts); any other gets one
optional `args` option. An invocation becomes the text `/name value ...`, as `main` rendered its
templates, and the deferred "thinking..." reply is then edited to `main`'s follow-up or deleted.
"""
from __future__ import annotations

import functools
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from hermes.core.text import utf16_len
from hermes.gateway.adapter import Command

STRING, INTEGER = 3, 4
TEXT_LIMIT = 100     # Discord refuses a whole sync when one description is longer
MAX_COMMANDS = 100
_P = "platform.discord.command."


@dataclass(frozen=True, slots=True)
class Option:
    name: str
    kind: int
    required: bool
    description: str                       # a locale key
    choices: tuple[tuple[str, str], ...] = ()   # (label or label key, value)
    default: str = ""


def _opt(name: str, command: str, *, required: bool = False, kind: int = STRING,
         choices: tuple[tuple[str, str], ...] = (), default: str = "") -> Option:
    return Option(name, kind, required, f"{_P}{command}.arg_{name}", choices, default)


_LEVELS = (("platform.discord.command.reasoning.choice_none", "none"), ("minimal", "minimal"), ("low", "low"),
           ("medium", "medium"), ("high", "high"), ("xhigh", "xhigh"), ("max", "max"),
           (f"{_P}reasoning.choice_ultra", "ultra"), (f"{_P}reasoning.choice_reset", "reset"),
           (f"{_P}reasoning.choice_show", "show"), (f"{_P}reasoning.choice_hide", "hide"))
_VOICE = tuple((f"{_P}voice.choice_{key}", value) for key, value in (
    ("join", "join"), ("channel", "channel"), ("leave", "leave"), ("mode_on", "on"), ("tts", "tts"),
    ("mode_off", "off"), ("status", "status")))

# `main`'s native commands (plugins/platforms/discord/adapter.py:101-171): description key, options,
# follow-up key.
NATIVE: dict[str, tuple[str, tuple[Option, ...], str | None]] = {
    "new": (f"{_P}new.description", (), f"{_P}new.followup"),
    "reset": (f"{_P}reset.description", (), f"{_P}reset.followup"),
    "model": (f"{_P}model.description", (_opt("name", "model"),), None),
    "reasoning": (f"{_P}reasoning.description", (_opt("effort", "reasoning", choices=_LEVELS),), None),
    "personality": (f"{_P}personality.description", (_opt("name", "personality"),), None),
    "retry": (f"{_P}retry.description", (), f"{_P}retry.followup"),
    "undo": (f"{_P}undo.description", (), None),
    "status": (f"{_P}status.description", (), f"{_P}status.followup"),
    "sethome": ("slash.sethome.description", (), None),
    "stop": (f"{_P}stop.description", (), f"{_P}stop.followup"),
    "steer": (f"{_P}steer.description", (_opt("prompt", "steer", required=True),), None),
    "plan": (f"{_P}plan.description", (_opt("task", "plan"),), None),
    "compress": (f"{_P}compress.description", (), None),
    "title": (f"{_P}title.description", (_opt("name", "title"),), None),
    "resume": ("slash.resume.description", (_opt("name", "resume"),), None),
    "usage": (f"{_P}usage.description", (), None),
    "help": (f"{_P}help.description", (), None),
    "insights": ("slash.insights.description", (_opt("days", "insights", kind=INTEGER, default="7"),), None),
    "reload": ("slash.reload.description", (_opt("target", "reload", choices=(
        ("slash.reload_mcp.description", "mcp"), (f"{_P}reload_skills.description", "skills"))),), None),
    "voice": (f"{_P}voice.description", (_opt("mode", "voice", choices=_VOICE),), None),
    "update": ("slash.update.description", (), f"{_P}update.followup"),
    "restart": (f"{_P}restart.description", (), f"{_P}restart.followup"),
    "approve": ("slash.approve.description", (_opt("scope", "approve"),), None),
    "deny": (f"{_P}deny.description", (_opt("scope", "deny"),), None),
    "queue": (f"{_P}queue.description", (_opt("prompt", "queue", required=True),), f"{_P}queue.followup"),
    "bg": ("slash.bg.description", (_opt("prompt", "bg", required=True),), f"{_P}bg.followup"),
    "btw": (f"{_P}btw.description", (_opt("question", "btw", required=True),), f"{_P}btw.followup"),
}


@functools.cache
def _catalog() -> dict[str, Any]:
    """The English locale texts shipped beside the package (empty when they cannot be read)."""
    from hermes.core.config.yaml import parse

    try:
        return parse((Path(__file__).resolve().parents[5] / "locales" / "en.yaml").read_text(encoding="utf-8"))
    except Exception:
        return {}


def text(key: str, fallback: str = "") -> str:
    node: Any = _catalog()
    for part in key.split("."):
        node = node.get(part) if isinstance(node, dict) else None
    return str(node) if isinstance(node, str | int | float) else fallback


def _cut(value: str) -> str:
    """The longest prefix within Discord's 100 UTF-16 units, never splitting a surrogate pair."""
    if utf16_len(value) <= TEXT_LIMIT:
        return value
    out, used = [], 0
    for char in value:
        used += 2 if ord(char) > 0xFFFF else 1
        if used > TEXT_LIMIT:
            break
        out.append(char)
    return "".join(out)


def payloads(commands: Sequence[Command]) -> list[dict[str, Any]]:
    """The global commands to register, at most Discord's 100, names as Discord takes them."""
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for command in commands:
        name = command.name.lower()[:32]
        if name in seen or not name or len(out) >= MAX_COMMANDS:
            continue
        seen.add(name)
        native = NATIVE.get(name)
        if native is not None:
            description = text(native[0], command.description)
            options = [_option(option) for option in native[1]]
        else:
            description = command.description
            options = [{"type": STRING, "name": "args", "description": "Arguments", "required": False}]
        out.append({"type": 1, "name": name, "description": _cut(description or f"Run /{name}"),
                    "options": options})
    return out


def _option(option: Option) -> dict[str, Any]:
    payload: dict[str, Any] = {"type": option.kind, "name": option.name,
                               "description": _cut(text(option.description, option.name)),
                               "required": option.required}
    if option.choices:
        payload["choices"] = [{"name": _cut(text(label, label) if "." in label else label), "value": value}
                              for label, value in option.choices]
    return payload


def same(current: list[dict[str, Any]], wanted: list[dict[str, Any]]) -> bool:
    """Whether Discord already holds exactly these commands (the fields Hermes sets)."""
    def shape(items: list[dict[str, Any]]) -> list[tuple[Any, ...]]:
        return sorted((int(c.get("type") or 1), str(c.get("name")), str(c.get("description") or ""),
                       tuple(_option_shape(o) for o in c.get("options") or ())) for c in items)

    return shape(current) == shape(wanted)


def _option_shape(option: dict[str, Any]) -> tuple[Any, ...]:
    choices = tuple((str(c.get("name")), c.get("value")) for c in option.get("choices") or ())
    return (int(option.get("type") or 0), str(option.get("name")), str(option.get("description") or ""),
            bool(option.get("required")), choices)


def invocation(data: dict[str, Any]) -> str:
    """An application command as the text `main` dispatched: `/name` and each option's value."""
    name = str(data.get("name") or "")
    given = {str(o.get("name")): o.get("value") for o in data.get("options") or () if isinstance(o, dict)}
    native = NATIVE.get(name)
    if native is not None:
        values = [str(given.get(o.name, o.default)) if given.get(o.name) not in (None, "") else o.default
                  for o in native[1]]
    else:
        values = [str(value) for value in given.values() if value not in (None, "")]
    return " ".join([f"/{name}", *values]).strip()


def followup(name: str) -> str | None:
    native = NATIVE.get(name)
    return text(native[2]) or None if native is not None and native[2] else None
