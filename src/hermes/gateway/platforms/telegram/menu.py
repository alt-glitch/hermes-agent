"""Telegram's visible commands, ranked before applying the profile's menu size limit."""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from hermes.gateway.adapter import Command

_PRIORITY = (
    "help", "new", "stop", "status", "resume", "model", "debug", "restart", "update", "verbose",
    "approve", "deny", "queue", "steer", "bg", "btw", "reasoning", "usage", "platforms", "profile", "whoami",
)


def _name(raw: str) -> str:
    slug = raw.lower().replace("-", "_")
    # Stripping non-ASCII letters could silently turn one command into another.
    if any(c.isalnum() and not c.isascii() for c in slug):
        return ""
    return re.sub("_+", "_", re.sub("[^a-z0-9_]", "", slug)).strip("_")


@dataclass(frozen=True, slots=True)
class Menu:
    limit: int = 60
    priority: tuple[str, ...] = _PRIORITY

    @classmethod
    def parse(cls, raw: object) -> Menu:
        if not isinstance(raw, Mapping):
            return cls()
        try:
            limit = max(1, min(100, int(raw.get("max_commands", 60))))
        except (TypeError, ValueError, OverflowError):
            limit = 60
        configured = raw.get("priority")
        names = configured if isinstance(configured, list) else [configured]
        priority = tuple(_name(name) for name in names if isinstance(name, str) and name.strip())
        match str(raw.get("priority_mode")).strip().lower():
            case "replace":
                return cls(limit, priority)
            case "append":
                return cls(limit, _PRIORITY + priority)
            case _:
                return cls(limit, priority + _PRIORITY)

    def entries(self, commands: Sequence[Command]) -> list[dict[str, str]]:
        descriptions: dict[str, str] = {}
        for command in commands:
            name = _name(command.name)
            if name and len(name) <= 32:
                # BotFather refuses these Unicode dashes.
                descriptions.setdefault(name, re.sub("[\u2012-\u2015\u2212]", "-", command.description[:256]))
        names = dict.fromkeys((*self.priority, *descriptions))
        ordered = [name for name in names if name in descriptions]
        return [{"command": name, "description": descriptions[name]} for name in ordered[:self.limit]]
