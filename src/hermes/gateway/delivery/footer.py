"""The runtime footer under a turn's final reply (`main` gateway/runtime_footer.py): `model · context % · cwd`, off by
default. `display.runtime_footer: {enabled, fields}`, with `display.platforms.<platform>.runtime_footer` over it
(`/footer on|off` saves it). Fields: `model` (vendor prefix dropped), `context_pct` (occupancy after the turn),
`latency` (the turn's wall clock, opt-in), `cwd` (home-relative); a field without data, or one this build does not
know (`served_model`: no routing alias here), is left out."""

import os
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from hermes.core.units import Seconds

DEFAULT_FIELDS = ("model", "context_pct", "cwd")
SEPARATOR = " · "


@dataclass(frozen=True, slots=True)
class Footer:
    enabled: bool = False
    fields: tuple[str, ...] = DEFAULT_FIELDS


def settings(user: Mapping[str, Any] | None, platform: str | None) -> Footer:
    """`main`'s `resolve_footer_config`: off < `display.runtime_footer` < the platform's own section."""
    display = (user or {}).get("display")
    display = display if isinstance(display, Mapping) else {}
    platforms = display.get("platforms")
    own = platforms.get(platform) if isinstance(platforms, Mapping) and platform else None
    enabled, fields = False, DEFAULT_FIELDS
    for section in (display.get("runtime_footer"), own.get("runtime_footer") if isinstance(own, Mapping) else None):
        if not isinstance(section, Mapping):
            continue
        if "enabled" in section:
            enabled = bool(section.get("enabled"))
        if isinstance(section.get("fields"), list) and section["fields"]:
            fields = tuple(str(field) for field in section["fields"])
    return Footer(enabled, fields)


def line(fields: Sequence[str], *, model: str, context_tokens: int, context_window: int, cwd: Path | None,
         seconds: Seconds | None, home: Path | None) -> str:
    """`main`'s `format_runtime_footer`: the fields that have data, joined; "" when none has. *home* is the
    account home a `cwd` under it is shown from (`~/...`)."""

    def context_pct() -> str:
        if context_window > 0 and context_tokens >= 0:
            return f"{max(0, min(100, round(context_tokens / context_window * 100)))}%"
        return ""

    shown: dict[str, Callable[[], str]] = {
        "model": lambda: model.rsplit("/", 1)[-1] if model else "",
        "context_pct": context_pct,
        "latency": lambda: _latency(seconds) if seconds is not None and seconds >= 0 else "",
        "cwd": lambda: _home_relative(cwd, home),
    }
    return SEPARATOR.join(value for field in fields if (render := shown.get(field)) and (value := render()))


def _latency(seconds: Seconds) -> str:
    if seconds < 1:
        return "<1s"
    total = round(seconds)
    if total < 60:
        return f"{total}s"
    minutes, rest = divmod(total, 60)
    return f"{minutes}m{rest:02d}s"


def _home_relative(cwd: Path | None, home: Path | None) -> str:
    if cwd is None or not str(cwd):
        return ""
    path, root = os.path.abspath(cwd), str(home) if home is not None else ""
    if root and (path == root or path.startswith(root + os.sep)):
        return "~" + path[len(root):]
    return path
