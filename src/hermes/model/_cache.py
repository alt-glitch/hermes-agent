"""Prompt-cache markers: where Anthropic-style `cache_control` breakpoints go, one function per layout.

At most four breakpoints: the system prompt, then the latest messages that can carry one. The
envelope layout (OpenAI-wire gateways that forward markers: OpenRouter, the Nous Portal, DashScope)
marks content parts, so a message without non-empty content cannot hold one. Markers live only on
the request copy; stored history stays plain strings.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from hermes.model.types import Route

BREAKPOINTS = 4
KIMI_PREFIXES = ("kimi", "moonshot", "k1.", "k2.", "k25")


def marker(ttl: str = "5m") -> dict[str, str]:
    return {"type": "ephemeral", "ttl": "1h"} if ttl == "1h" else {"type": "ephemeral"}


def envelope_markers(route: Route) -> bool:
    """Whether this chat-completions route takes markers for its model."""
    policy = route.quirks.cache_markers
    if not policy:
        return False
    model = route.model.lower()
    flat = model.rsplit("/", 1)[-1]
    families = {"claude": "claude" in model, "kimi": flat.startswith(KIMI_PREFIXES) or "moonshot" in model,
                "qwen": "qwen" in model}
    return any(families[name] for name in policy.split("_"))


def _carries(message: Mapping[str, Any]) -> bool:
    content = message.get("content")
    if isinstance(content, list):
        return bool(content) and isinstance(content[-1], dict)
    return isinstance(content, str) and content != ""


def _mark(message: dict[str, Any], cache: dict[str, str]) -> dict[str, Any]:
    content = message.get("content")
    if isinstance(content, str):
        return {**message, "content": [{"type": "text", "text": content, "cache_control": cache}]}
    if isinstance(content, list) and content and isinstance(content[-1], dict):
        return {**message, "content": [*content[:-1], {**content[-1], "cache_control": cache}]}
    return message


def mark_envelope(messages: list[dict[str, Any]], ttl: str = "5m") -> list[dict[str, Any]]:
    """The system prompt and the latest messages that can hold a marker, up to four in all."""
    if not messages:
        return messages
    cache = marker(ttl)
    out = list(messages)
    used = 0
    if out[0].get("role") == "system":
        out[0] = _mark(out[0], cache)
        used = 1
    candidates = [i for i, m in enumerate(out) if m.get("role") != "system" and _carries(m)]
    for index in candidates[-(BREAKPOINTS - used):]:
        out[index] = _mark(out[index], cache)
    return out
