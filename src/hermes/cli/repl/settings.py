"""The chat's display settings: read once from `display.*`, changed by slash commands for this
session, and the choices a command persists written back to config.yaml."""

from __future__ import annotations

import contextlib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_PERSISTED = {"busy_input_mode": "display.busy_input_mode", "tool_progress": "display.tool_progress",
              "timestamps": "display.timestamps"}


@dataclass
class Settings:
    home: Path
    busy_input_mode: str = "interrupt"
    tool_progress: str = "all"
    statusbar_hidden: bool = False
    timestamps: bool = False
    layout: str = "modern"
    skin: str = "default"
    paste_lines: int = 5
    paste_chars: int = 2000
    busy_tip_shown: bool = False
    extra: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_config(cls, config: Mapping[str, Any], home: Path) -> Settings:
        display = config.get("display")
        display = display if isinstance(display, Mapping) else {}

        def number(key: str, default: int) -> int:
            value = display.get(key, config.get(key, default))
            return value if isinstance(value, int) and not isinstance(value, bool) else default

        return cls(home=home, busy_input_mode=str(display.get("busy_input_mode") or "interrupt"),
                   tool_progress=str(display.get("tool_progress") or "all"),
                   statusbar_hidden=display.get("show_status_bar") is False,
                   timestamps=bool(display.get("timestamps", False)),
                   layout=str(display.get("cli_layout") or "modern"), skin=str(display.get("skin") or "default"),
                   paste_lines=number("paste_collapse_threshold", 5),
                   paste_chars=number("paste_collapse_char_threshold", 2000),
                   busy_tip_shown=_seen(config, "busy_input_prompt"))

    def get(self, name: str) -> Any:
        return getattr(self, name) if hasattr(self, name) and name != "extra" else self.extra.get(name)

    def set(self, name: str, value: Any) -> None:
        if hasattr(self, name) and name != "extra":
            setattr(self, name, value)
        else:
            self.extra[name] = value
        if name in _PERSISTED:
            from hermes.core.config.store import ConfigStore

            ConfigStore(self.home).set(tuple(_PERSISTED[name].split(".")), value)

    def take_busy_tip(self) -> bool:
        """True the first time text is typed while a turn runs, once per profile: the answer is kept
        as `onboarding.seen.busy_input_prompt` in config.yaml."""
        if self.busy_tip_shown:
            return False
        self.busy_tip_shown = True
        from hermes.core.config.store import ConfigStore

        with contextlib.suppress(OSError, ValueError):
            ConfigStore(self.home).set(("onboarding", "seen", "busy_input_prompt"), True)
        return True


def _seen(config: Mapping[str, Any], flag: str) -> bool:
    onboarding = config.get("onboarding")
    seen = onboarding.get("seen") if isinstance(onboarding, Mapping) else None
    return isinstance(seen, Mapping) and seen.get(flag) is True
