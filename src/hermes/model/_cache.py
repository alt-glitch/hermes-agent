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


def _mark_native(message: dict[str, Any], cache: dict[str, str]) -> dict[str, Any]:
    """Native layout: a tool result or an empty message takes the marker on the message (the Messages
    converter moves it onto its last block); text becomes a marked part."""
    content = message.get("content")
    if message.get("role") == "tool" or content is None or content == "":
        return {**message, "cache_control": cache}
    return _mark(message, cache)


def _split_system(message: dict[str, Any], prefix: str | None, cache: dict[str, str], *, mark_rest: bool
                  ) -> tuple[dict[str, Any], int] | None:
    """The system prompt as [stable head, rest] so the head stays cached when the rest changes."""
    content = message.get("content")
    if not prefix or not isinstance(content, str) or not content.startswith(prefix):
        return None
    if not content[len(prefix):].strip():
        return None
    rest = {"type": "text", "text": content[len(prefix):], **({"cache_control": cache} if mark_rest else {})}
    return {**message, "content": [{"type": "text", "text": prefix, "cache_control": cache}, rest]}, 1 + mark_rest


def completed_endpoints(messages: list[dict[str, Any]]) -> list[int]:
    """Ends of completed exchanges: the last result of each tool round, and each user or assistant turn
    that something already answered."""
    ends: list[int] = []
    index = 0
    while index < len(messages):
        message = messages[index]
        role = message.get("role")
        if role == "system":
            index += 1
            continue
        if role == "tool" or (role == "assistant" and message.get("tool_calls")):
            start = index + 1 if role == "assistant" else index
            end = start
            while end < len(messages) and messages[end].get("role") == "tool":
                end += 1
            if role == "assistant" and end > start:
                ends.append(end - 1)
            index = end
            continue
        open_turn = (role == "user" and index + 1 < len(messages)) or (
            role == "assistant" and message.get("content") in (None, ""))
        if not open_turn:
            ends.append(index)
        index += 1
    return ends


def mark_native(messages: list[dict[str, Any]], *, tool_layout: bool, system_prefix: str | None = None,
                ttl: str = "5m") -> list[dict[str, Any]]:
    """Breakpoints for the Messages wire. `tool_layout` (Anthropic's own API, which caches the tool
    list): the stable system head and the last two completed exchanges; the caller marks the last tool.
    Otherwise the system prompt and the latest three messages."""
    if not messages:
        return messages
    cache = marker(ttl)
    out = list(messages)
    has_system = out[0].get("role") == "system"
    if tool_layout:
        if has_system and (split := _split_system(out[0], system_prefix, cache, mark_rest=False)):
            out[0] = split[0]
        for index in completed_endpoints(out)[-2:]:
            out[index] = _mark_native(out[index], cache)
        return out
    used = 0
    if has_system:
        split = _split_system(out[0], system_prefix, cache, mark_rest=True)
        out[0], used = split if split else (_mark(out[0], cache), 1)
    candidates = [i for i, m in enumerate(out) if m.get("role") != "system"]
    for index in candidates[-(BREAKPOINTS - used):]:
        out[index] = _mark_native(out[index], cache)
    return out
