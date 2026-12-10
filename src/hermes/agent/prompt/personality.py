"""Personalities and the user's own system-prompt overlay.

The overlay is not part of the pinned prompt: it is appended to the system message of each request
(`Transcript.overlay`) and never stored, so switching personality changes no stored byte. It is, in
order: `HERMES_EPHEMERAL_SYSTEM_PROMPT`; the personality `display.personality` names (built-ins,
then the root `personalities:` block, then `agent.personalities`, later winning); else
`agent.system_prompt`.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from hermes.core.config.migration_table import BUILTIN_PERSONALITIES, NEUTRAL_PERSONALITIES


class UnknownPersonality(ValueError):
    """No personality by that name; the message lists the ones there are."""


def available(config: Any) -> dict[str, Any]:
    """Every personality by canonical name: the built-ins overlaid by the user's."""
    merged: dict[str, Any] = dict(BUILTIN_PERSONALITIES)
    for user in (config.get("personalities"), config.get(("agent", "personalities"))):
        if isinstance(user, Mapping):
            for name, definition in user.items():
                key = str(name).strip().lower()
                if key and key not in NEUTRAL_PERSONALITIES:
                    merged[key] = definition
    return merged


def resolve(name: object, config: Any) -> tuple[str, str]:
    """`(canonical name, prompt text)`; `("", "")` for none/default/neutral."""
    key = canonical(name)
    if not key:
        return "", ""
    known = available(config)
    if key not in known:
        names = ", ".join(f"`{n}`" for n in sorted(known))
        raise UnknownPersonality(f"Unknown personality: `{str(name).strip()}`.\n\nAvailable: `none`, {names}")
    return key, render(known[key])


def canonical(name: object) -> str:
    key = str(name or "").strip().lower()
    return "" if key in NEUTRAL_PERSONALITIES else key


def render(definition: object) -> str:
    """A personality's prompt text: a string (or list of lines), or `{system_prompt, tone, style}`."""
    if isinstance(definition, Mapping):
        parts = [definition.get("system_prompt", "")]
        if definition.get("tone"):
            parts.append(f"Tone: {definition['tone']}")
        if definition.get("style"):
            parts.append(f"Style: {definition['style']}")
        return "\n".join(str(part).strip() for part in parts if str(part).strip())
    return _text(definition)


def overlay(config: Any, environ: Mapping[str, str]) -> str:
    if text := environ.get("HERMES_EPHEMERAL_SYSTEM_PROMPT", ""):
        return text
    name = canonical(config.get(("display", "personality")))
    known = available(config)
    if name and name in known:
        return render(known[name])
    return _text(config.get(("agent", "system_prompt")))


def _text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, list):
        return "\n".join(str(item).strip() for item in value if str(item).strip())
    return str(value).strip()
