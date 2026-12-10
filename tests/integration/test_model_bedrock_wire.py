"""Bedrock requests against what `main` put on the network for the same config.

`contracts/intended/fixtures/provider_wire_bedrock.json` holds, per case, the main-loop request `main`
sends (its snapshot conversation, the wire its runtime resolver picks, dispatched through its own
boto3 Converse call or AnthropicBedrock client, taken below them with no AWS network): guardrails from
`bedrock.guardrail`, inference-profile and foundation-model ARNs as model ids, and the resend after
Bedrock refuses a cache point. SigV4 headers are computed per request and left out on both sides.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from hermes.model import ChatRequest, RouteRequest, build_request, classify, repair, resolve

FIXTURE = Path(__file__).resolve().parents[2] / "contracts" / "intended" / "fixtures" / "provider_wire_bedrock.json"
CASES: dict[str, Any] = json.loads(FIXTURE.read_text(encoding="utf-8"))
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
SIGNING = frozenset({"authorization", "content-length", "accept"})


def _yaml(text: str) -> dict[str, Any]:
    from ruamel.yaml import YAML

    return json.loads(json.dumps(YAML(typ="safe").load(text) or {}))


def _route(case: dict[str, Any]):
    config = _yaml(case["config"]) if case["config"] else {}
    base_url = f"https://bedrock-runtime.{case['region']}.amazonaws.com"
    request = RouteRequest(provider="bedrock", model=case["model"], base_url=base_url, config=config)
    return resolve(request, {"AWS_REGION": case["region"]})


def _shape(sent: Any) -> dict[str, Any]:
    headers = {k.lower(): v for k, v in sent.headers if k.lower() not in SIGNING}
    return {"method": sent.method, "url": sent.url, "headers": headers, "body": json.loads(json.dumps(sent.body))}


def _want(recorded: dict[str, Any]) -> dict[str, Any]:
    return {**recorded, "headers": {k: v for k, v in recorded["headers"].items() if k not in SIGNING}}


REQUEST = ChatRequest(MESSAGES, TOOLS, session_id="wire-snapshot")


def _steady(case: dict[str, Any]) -> dict[str, Any]:
    """What `main` sends for the case from its second request on. Nova refuses a cache point on its tool
    list; `main` sends one, is refused, resends without it and remembers that for the process
    (agent/bedrock_adapter.py:643-676). The rewrite leaves it out from the start (REASONS.md)."""
    nova_tools_refused = "amazon.nova" in case["model"] and "toolConfig/tools" in case.get("rejection", {}).get(
        "message", "")
    return case["retry"] if nova_tools_refused else case["request"]


@pytest.mark.parametrize("name", sorted(CASES))
def test_bedrock_request_matches_main(name: str) -> None:
    case = CASES[name]
    assert _shape(build_request(_route(case), REQUEST)) == _want(_steady(case))


@pytest.mark.parametrize("name", sorted(n for n in CASES if "retry" in CASES[n]))
def test_bedrock_resend_after_a_refused_cache_point_matches_main(name: str) -> None:
    """Bedrock's own refusal wording, through the client's error reading, into `repair`."""
    case = CASES[name]
    route = _route(case)
    refused = classify(case["rejection"]["status"], "ValidationException: " + case["rejection"]["message"])
    repaired = repair(route, REQUEST, refused)
    if _steady(case) is case["retry"]:
        assert repaired is None  # nothing left to strip: the first request was already the resend
        return
    assert repaired is not None
    assert _shape(build_request(repaired.route, repaired.request)) == _want(case["retry"])
    assert _shape(build_request(repaired.route, REQUEST)) == _want(case["retry"]), "the verdict stays on the route"
