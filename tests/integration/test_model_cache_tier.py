"""The prompt-cache tier against `main`, over scripted sessions with time gaps, and the 1h markers on
the wire.

`contracts/intended/fixtures/provider_wire_cache_tier.json` holds `main`'s decisions: for each session
(a `prompt_caching.cache_ttl` value, a source, then requests with what their replies read and wrote
from the cache, and user messages at given times) the tier `main` sends from each user message on,
taken by running `main`'s own `adaptive_start_tier` / `record_cache_response` /
`maybe_upgrade_cache_tier(now=)` with its clock injected (`_refs/tmp/model-wire/scripts/capture_tier.py`).
It also holds `main`'s request with the 1h tier on four routes that carry markers.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from hermes.model import ChatRequest, RouteRequest, build_request, resolve
from hermes.model.cache_tier import CacheTier, keepalive_request, marker_ttl, next_tier, start_tier, touched

FIXTURE = json.loads((Path(__file__).resolve().parents[2] / "contracts" / "intended" / "fixtures"
                      / "provider_wire_cache_tier.json").read_text(encoding="utf-8"))
SESSIONS = {session["name"]: session for session in FIXTURE["sessions"]}
MESSAGES = (
    {"role": "system", "content": "You are a test agent."},
    {"role": "user", "content": "list files"},
    {"role": "assistant", "content": "", "tool_calls": [{"id": "call_1", "type": "function", "function": {
        "name": "terminal", "arguments": "{\"command\": \"ls\"}"}}]},
    {"role": "tool", "tool_call_id": "call_1", "content": "a.txt\nb.txt"},
    {"role": "user", "content": "thanks, now summarize"},
)
TOOLS = ({"type": "function", "function": {
    "name": "terminal", "description": "Run a shell command.",
    "parameters": {"type": "object", "properties": {"command": {"type": "string"}}, "required": ["command"]}}},)


def _replay(session: dict[str, Any]) -> list[str | None]:
    tier: CacheTier = start_tier(session["setting"], session["source"])
    touched_at: float | None = None
    out = [tier.ttl]
    for event in session["events"]:
        if event[0] == "reply":
            _, sent_at, read, write = event
            touched_at = float(sent_at) if touched(read, write) else touched_at
        else:
            tier = next_tier(tier, now=float(event[1]), touched_at=touched_at)
            out.append(tier.ttl)
    return out


@pytest.mark.parametrize("name", sorted(SESSIONS))
def test_the_tier_follows_main_over_the_session(name: str) -> None:
    assert _replay(SESSIONS[name]) == SESSIONS[name]["tiers"]


@pytest.mark.parametrize("name", sorted(FIXTURE["one_hour_requests"]))
def test_one_hour_markers_on_the_wire_match_main(name: str) -> None:
    cell = FIXTURE["one_hour_requests"][name]
    route = resolve(RouteRequest(provider=cell["provider"], model=cell["model"], base_url=cell["base_url"],
                                 api_key="sk-tes...0000"), {})
    ttl = marker_ttl(CacheTier("1h", auto=True, adaptive=True), route)
    sent = build_request(route, ChatRequest(MESSAGES, TOOLS, session_id="wire-snapshot", cache_ttl=ttl))
    recorded = cell["unset"]
    want = {k: v for k, v in recorded.items() if k not in ("timeout", "extra_headers", "extra_body")}
    want.update(recorded.get("extra_body") or {})
    ours = json.loads(re.sub(r"client=hermes-client-v[^\"]*", "client=hermes-client-v<VERSION>", json.dumps(sent.body)))
    ours.pop("stream", None)
    ours.pop("stream_options", None)
    assert _markers(ours) == _markers(want) and ours == want


@pytest.mark.parametrize("name", sorted(FIXTURE["one_hour_requests"]))
def test_the_keepalive_is_the_request_main_warms_with(name: str) -> None:
    """agent/prompt_cache_lifecycle/warmer.py:822-841: the same request, not streamed, one output token,
    OpenRouter's response cache bypassed on chat completions."""
    cell = FIXTURE["one_hour_requests"][name]
    route = resolve(RouteRequest(provider=cell["provider"], model=cell["model"], base_url=cell["base_url"],
                                 api_key="sk-tes...0000"), {})
    request = ChatRequest(MESSAGES, TOOLS, session_id="wire-snapshot", cache_ttl=marker_ttl(CacheTier("1h"), route))
    planned = keepalive_request(route, request)
    assert planned is not None
    sent = build_request(*planned, stream=False)
    recorded = cell["keepalive"]
    want = {k: v for k, v in recorded.items() if k not in ("timeout", "extra_headers", "extra_body")}
    want.update(recorded.get("extra_body") or {})
    ours = json.loads(re.sub(r"client=hermes-client-v[^\"]*", "client=hermes-client-v<VERSION>", json.dumps(sent.body)))
    assert ours == want
    headers = dict(sent.headers)
    for name_, value in (recorded.get("extra_headers") or {}).items():
        assert headers.get(name_) == value


def _markers(body: Any) -> list[Any]:
    """Every cache_control in the body, in order (the first difference worth reading)."""
    found: list[Any] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if "cache_control" in node:
                found.append(node["cache_control"])
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(body)
    return found
