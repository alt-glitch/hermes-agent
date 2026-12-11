"""The session-title request each route sends, against what `main` put on the network for it.

`contracts/intended/fixtures/provider_wire_title.json` holds, per route, the request `main`'s
`agent.title_generator.generate_title` sent (captured below its SDKs, at the HTTP transport, with the
session's runtime as `agent/turn_context.py` passes it; SDK-only headers and credentials dropped). The
rewrite builds the same call the way the agent does: the side-task route from `auxiliary_request`
with reasoning off, and a `ChatRequest` with the title prompt, `max_tokens=512`, the task's 30 s
timeout and the `session_title` JSON schema as `response_format`.
"""
from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from typing import Any

import pytest

from hermes.model import ApiMode, ChatRequest, Reasoning, RouteRequest, auxiliary_request, build_request, resolve

FIXTURE = Path(__file__).resolve().parents[2] / "contracts" / "intended" / "fixtures" / "provider_wire_title.json"
CASES: dict[str, Any] = json.loads(FIXTURE.read_text(encoding="utf-8"))
TITLE_FORMAT = {"type": "json_schema", "json_schema": {"name": "session_title", "strict": True, "schema": {
    "type": "object", "properties": {"title": {"type": "string"}}, "required": ["title"],
    "additionalProperties": False}}}
# `main`'s side-task clients stream on the Messages and Responses wires and not on the others.
STREAMED = {ApiMode.ANTHROPIC: True, ApiMode.RESPONSES: True}
# Signing and transport headers the HTTP client adds (`client.py`), not the wire.
TRANSPORT = frozenset({"authorization", "x-api-key", "accept", "accept-encoding", "content-length"})


# Cells that must not match yet (strict); empty since side tasks keep the conversation's model.
PENDING: frozenset[str] = frozenset()


def _title_messages() -> tuple[dict[str, Any], ...]:
    """The title prompt and the user's opener, as `main` sent them on the chat wire."""
    messages = CASES["openrouter"]["request"]["body"]["messages"]
    return tuple(dict(m) for m in messages)


def _config(case: dict[str, Any]) -> dict[str, Any]:
    section = {"provider": case["provider"], "default": case["model"], "base_url": case["base_url"]}
    return {"model": section}


def _ours(case: dict[str, Any]) -> dict[str, Any]:
    config = _config(case)
    main = RouteRequest.from_section(config["model"], None, api_key="sk-test", config=config)
    side = dataclasses.replace(auxiliary_request(config, "title_generation", main), reasoning=Reasoning(False, None))
    environ = {"AWS_REGION": "us-east-1"} if case["provider"] == "bedrock" else {}
    route = resolve(side, environ)
    request = ChatRequest(_title_messages(), (), session_id="title-session", max_tokens=512, timeout=30.0,
                          response_format=TITLE_FORMAT)
    sent = build_request(route, request, stream=STREAMED.get(route.api_mode, False))
    headers = {name.lower(): value for name, value in sent.headers if name.lower() not in TRANSPORT}
    return {"method": sent.method, "url": sent.url, "headers": headers, "body": json.loads(json.dumps(sent.body))}


def _want(case: dict[str, Any]) -> dict[str, Any]:
    request = dict(case["request"])
    request["headers"] = {k: v for k, v in request["headers"].items() if k not in TRANSPORT}
    return request


def _version_free(value: dict[str, Any]) -> dict[str, Any]:
    """User agents carry the build's version on both sides (`unknown` in `main`'s checkout)."""
    headers = {k: ("<agent>" if k == "user-agent" else v) for k, v in value["headers"].items()}
    return {**value, "headers": headers}


@pytest.mark.parametrize("name", sorted(CASES))
def test_title_request_matches_main(name: str) -> None:
    case = CASES[name]
    matches = _version_free(_ours(case)) == _version_free(_want(case))
    if name in PENDING:
        assert not matches, f"{name} matches now: remove it from PENDING"
        pytest.xfail("the side-task model for provider auto")
    assert matches


def test_side_tasks_keep_the_conversation_model_unless_a_title_opts_into_the_fast_one() -> None:
    """`main`'s `_resolve_auto_route`: "auto" is the main provider and main model; only titles may opt
    into the provider's side-task model (`prefer_fast_model`); a side task that names a provider but no
    model gets that provider's side-task model."""
    main = RouteRequest(provider="zai", model="glm-5.1")
    assert auxiliary_request({}, "compression", main).model == "glm-5.1"
    assert auxiliary_request({}, "title_generation", main).model == "glm-5.1"
    fast = {"auxiliary": {"title_generation": {"prefer_fast_model": True}, "compression": {"prefer_fast_model": True}}}
    assert auxiliary_request(fast, "title_generation", main).model == "glm-4.5-flash"
    assert auxiliary_request(fast, "compression", main).model == "glm-5.1"
    named = {"auxiliary": {"compression": {"provider": "anthropic"}}}
    side = auxiliary_request(named, "compression", main)
    assert (side.provider, side.model) == ("anthropic", "claude-haiku-4-5-20251001")
