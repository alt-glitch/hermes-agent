"""The google port's wire code against main's google plugin, case by case (tests/differential/google_wire.py runs
each side's modules over the same corpus): the error policy's decision for Google's error replies, the tool-schema
translation, the Interactions request for a transcript, the stream translation and the HTTP error words. The
port carries main's modules close to verbatim; this proves the changes made for API 1.6 changed none of it."""

import base64
import itertools
import json
import random
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from tests.differential import oneshot
from tests.integration.google_standin import call_reply, text_reply

pytestmark = pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine")

MAIN_PLUGIN = "/home/dev/workspaces/_refs/repos/hermes-official-plugins/google"
PORT = str(Path(__file__).resolve().parents[2] / "plugins" / "google")
RUNNER = str(Path(__file__).with_name("google_wire.py"))
MAIN_PYTHON = oneshot.MAIN_BIN.with_name("python")

MESSAGES = (
    "You have reached your monthly allowance for gemini-4-neon",
    "Quota exceeded for quota metric 'Generate Content API requests per minute'",
    "Rate limit exceeded for model gemini-4-carbon (limit: 0 requests per month)",
    "User location is not supported for the API use.",
    "Stored interactions are not supported for per-user quota",
    "Model gemini-4-argon is not supported for per-user quota",
    "Request had insufficient authentication scopes.",
    "The OAuth client is not authorized to use this API.",
    "The caller does not have permission",
    "Request contains an invalid argument.",
    "Requested entity was not found.",
    "The model is overloaded. Please try again later.",
    "Deadline expired before operation could complete.",
    "Request had invalid authentication credentials.",
)
STATUSES = ("RESOURCE_EXHAUSTED", "PERMISSION_DENIED", "INVALID_ARGUMENT", "UNAUTHENTICATED", "NOT_FOUND",
            "UNAVAILABLE", "DEADLINE_EXCEEDED", "FAILED_PRECONDITION", "")


def _details(rng: random.Random) -> list[dict[str, Any]]:
    picks = [
        {"@type": "type.googleapis.com/google.rpc.ErrorInfo", "reason": rng.choice(
            ["RATE_LIMIT_EXCEEDED", "SERVICE_DISABLED", "ACCESS_TOKEN_SCOPE_INSUFFICIENT", "API_KEY_INVALID",
             "LOCATION_UNSUPPORTED"]), "metadata": {"service": "generativelanguage.googleapis.com"}},
        {"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [{"quotaId": rng.choice(
            ["GenerateRequestsPerMinutePerProjectPerModel", "GenerateContentRequestsPerMonthPerUser",
             "TokensPer30DaysPerUser", "RequestsPerDayPerUser"]), "quotaValue": "0"}]},
        {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": rng.choice(["3s", "45.5s", "900s"])},
    ]
    return rng.sample(picks, rng.randint(0, len(picks)))


def corpus(seed: int = 7) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    cases: list[dict[str, Any]] = []
    for status in (400, 401, 402, 403, 404, 408, 429, 500, 503, 504):
        for _ in range(10):
            error: dict[str, Any] = {"code": rng.choice([status, "too_many_requests", "invalid_request"]),
                                     "message": rng.choice(MESSAGES), "status": rng.choice(STATUSES)}
            if rng.random() < 0.6:
                error["details"] = _details(rng)
            body: Any = {"error": error} if rng.random() < 0.8 else [{"error": error}]
            cases.append({"kind": "classify", "status": status, "body": body,
                          "retry_after": rng.choice([None, "5", "120", "600", "86400", 30]),
                          "model": rng.choice(["gemini-4-neon", "gemini-flash-lite-latest", None])})
            cases.append({"kind": "http_error", "status": status, "headers": {"Retry-After": rng.choice(["", "7"])},
                          "text": json.dumps(body), "base_url": "https://generativelanguage.googleapis.com/v1beta",
                          "model": "gemini-4-hydrogen"})
    leaves: list[dict[str, Any]] = [
        {"type": "string"}, {"type": ["string", "null"]}, {"type": ["integer", "string"]}, {"enum": [1, 2, "x"]},
        {"type": "string", "format": "date-time", "pattern": "^a"}, {"$ref": "#/$defs/thing"},
        {"anyOf": [{"type": "string"}, {"type": "null"}]}, {"type": "array", "items": {"$ref": "#/$defs/thing"}},
        {"type": "number", "minimum": 0, "exclusiveMaximum": 5}, {"const": "fixed"}, {"type": "object"},
        {"oneOf": [{"type": "integer"}, {"type": "array", "items": {"type": "string"}}]},
    ]
    for combo in itertools.combinations(range(len(leaves)), 3):
        properties = {f"p{i}": leaves[i] for i in combo}
        cases.append({"kind": "schema", "schema": {
            "type": "object", "properties": properties, "required": [f"p{combo[0]}"], "additionalProperties": False,
            "$defs": {"thing": {"type": "object", "properties": {"n": {"type": ["integer", "null"]},
                                                                 "self": {"$ref": "#/$defs/thing"}}}}}})
    png = "data:image/png;base64," + base64.b64encode(b"\x89PNG fake").decode()
    for index in range(40):
        call = {"id": f"fc-{index}", "type": "function", "function": {"name": "todo", "arguments": '{"a": 1}'}}
        if index % 3:
            call["extra_content"] = {"google": {"thought_signature": f"sig-{index}"}}
        messages: list[dict[str, Any]] = [{"role": "system", "content": "Be brief."},
                                          {"role": "user", "content": rng.choice([
                                              "hi", [{"type": "text", "text": "look"},
                                                     {"type": "image_url", "image_url": {"url": png}}]])}]
        if index % 2:
            messages += [{"role": "assistant", "content": rng.choice([None, "", "calling"]), "tool_calls": [call]},
                         {"role": "tool", "tool_call_id": call["id"],
                          "content": rng.choice(['{"ok": true}', "plain text", "[1, 2]"])}]
        tools = [{"type": "function", "function": {"name": "todo", "description": "Todos",
                                                   "parameters": cases[-1 - index]["schema"]
                                                   if cases[-1 - index]["kind"] == "schema" else {"type": "object"}}}]
        cases.append({"kind": "request", "args": {
            "model": rng.choice(["gemini-4-hydrogen", "gemini-3.5-flash-lite"]), "messages": messages,
            "tools": tools if index % 4 else None, "tool_choice": rng.choice([None, "auto", "required", "none"]),
            "max_tokens": rng.choice([None, 64, 300000]), "stop": rng.choice([None, "END", ["a", "b"]]),
            "thinking_config": rng.choice([None, {"thinkingLevel": "low", "includeThoughts": False},
                                           {"thinking_level": "xhigh", "include_thoughts": True}]),
            "response_format": rng.choice([None, {"type": "json_object"}, {"type": "json_schema", "json_schema": {
                "name": "r", "schema": {"type": "object", "properties": {"x": {"type": "string"}}}}}])}})
    streams = [text_reply("Hello."), call_reply("todo", {"todos": []}), call_reply("noargs", {}),
               [*text_reply("cut")[:-1], {"event_type": "interaction.completed", "interaction": {
                   "id": "i", "status": "incomplete", "usage": {"total_input_tokens": 3}}}],
               [{"event_type": "step.start", "index": 0, "step": {"type": "function_call", "id": "f", "name": "x"}},
                {"event_type": "step.delta", "index": 0, "delta": {"type": "arguments_delta", "arguments": '{"a":'}},
                {"event_type": "step.delta", "index": 0, "delta": {"type": "arguments_delta", "arguments": "1}"}},
                {"event_type": "interaction.status_update", "status": "in_progress"},
                {"event_type": "interaction.completed", "interaction": {"id": "i", "status": "requires_action"}}],
               [{"event_type": "interaction.completed", "interaction": {"id": "i", "status": "failed", "errors": [
                   {"code": "internal", "message": "boom"}]}}]]
    for events in streams:
        cases.append({"kind": "stream", "events": events, "model": "gemini-4-neon"})
    now = 1_800_000_000
    good = {"iss": "https://accounts.google.com", "aud": "cid", "exp": now + 60, "sub": "42", "nonce": "n",
            "email": "a@b.c"}
    for change in ({}, {"iss": "https://evil.example"}, {"aud": "other"}, {"aud": ["cid", "x"], "azp": "cid"},
                   {"aud": ["cid", "x"], "azp": "x"}, {"exp": now - 3600}, {"exp": "soon"}, {"nonce": "m"},
                   {"sub": ""}, {"iss": "accounts.google.com", "email_verified": True}):
        claims = {**good, **change}
        token = "e30." + base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode() + ".sig"
        cases.append({"kind": "id_token", "token": token, "client": "cid", "nonce": "n", "now": now})
    for token in ("", "a.b", "a.!!!.c", "e30.WzFd.c"):
        cases.append({"kind": "id_token", "token": token, "client": "cid", "nonce": None, "now": now})
    scope = "https://www.googleapis.com/auth/generative-language.peruserquota"
    for value in (None, "", "openid email", f"openid {scope}", f"  {scope}  email "):
        cases.append({"kind": "scopes", "scope": value})
    for date in (None, "", "nonsense", "Thu, 15 Jan 2027 08:00:00 GMT", "Wed, 14 Jan 2027 08:00:00 GMT"):
        cases.append({"kind": "date_offset", "date": date, "now": 1_800_000_000.5})
    for seconds in (None, 0, 1, 59, 60, 3599, 3661, 86400, 90061, 2_678_400):
        cases.append({"kind": "countdown", "seconds": seconds})
    return cases


def side(python: list[str], plugin: str, cases: list[dict[str, Any]]) -> list[Any]:
    done = subprocess.run([*python, RUNNER, plugin], input=json.dumps(cases), capture_output=True, text=True,
                          timeout=300, check=False, cwd="/tmp")
    assert done.returncode == 0, done.stderr[-2000:]
    return json.loads(done.stdout)


def test_the_ports_wire_code_answers_every_case_as_mains_does() -> None:
    cases = corpus()
    main = side([str(oneshot.BSH), str(MAIN_PYTHON)], MAIN_PLUGIN, cases)
    ours = side([sys.executable], PORT, cases)
    differing = [(case, m, o) for case, m, o in zip(cases, main, ours, strict=True) if m != o]
    assert not differing, json.dumps(differing[:3], indent=1, default=str)[:4000]
    assert sum("error" in m for m in main) < len(cases) / 4   # the corpus mostly exercises real answers
