"""The request every provider receives, against `main`'s recorded wire (`contracts/fixtures/
provider_wire_snapshot*.json`, 78 + 35 cells).

`main` records the keyword arguments its SDK clients receive. Those clients merge `extra_body` into the
JSON body, send `extra_headers` as headers and use `timeout` for the socket, so each cell is projected
onto what goes over the network (body, headers, timeouts) and compared with the request
`hermes.model.build_request` produces for the same conversation, provider, model, endpoint and
reasoning setting. Run this file as a script for the `MATCH: n of 113` line.
"""

import dataclasses
import json
import re
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from hermes.core.units import seconds
from hermes.model import ApiMode, ChatRequest, Reasoning, RouteRequest, build_request, catalog, resolve

CONTRACTS = Path(__file__).resolve().parents[2] / "contracts"
SESSION = "wire-snapshot"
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
REASONING: dict[str, Reasoning | None] = {
    "unset": None, "high": Reasoning(True, "high"), "off": Reasoning(False, None),
    "minimal": Reasoning(True, "minimal"), "low": Reasoning(True, "low"), "xhigh": Reasoning(True, "xhigh"),
    "none": Reasoning(True, "none"),
}
META = frozenset({"model", "base_url", "api_mode", "provider", "agent_kwargs", "aux_options", "agent_attrs", "case"})
STREAM_KEYS = ("stream", "stream_options")

# Cells this build does not produce yet; each must fail (strict), so a cell that starts matching
# has to leave this list.
PENDING: frozenset[str] = frozenset()

# Cells of a provider that left core with its plugin, as in `main`: Gemini is the google port's (plugins/google),
# whose requests are judged against `main`'s google plugin (tests/differential/test_plugins_google_gemini_vs_main.py,
# test_plugins_google_wire_vs_main.py). Core must not serve the provider while its cells are set aside here.
LEFT_CORE = {"gemini": frozenset({"stream:gemini-native", "stream:gemini-openai", "variant:gemini-max-tokens"})}


def _cells() -> dict[str, dict[str, Any]]:
    """`main`'s cells, the intended file where the rewrite differs on purpose (contracts/intended)."""
    cells: dict[str, dict[str, Any]] = {}
    for name in ("provider_wire_snapshot.json", "provider_wire_snapshot_variants.json"):
        intended = CONTRACTS / "intended" / "fixtures" / name
        path = intended if intended.exists() else CONTRACTS / "fixtures" / name
        cells.update(json.loads(path.read_text(encoding="utf-8")))
    return cells


def _project(kwargs: Mapping[str, Any], *, bedrock_messages: bool = False) -> dict[str, Any]:
    """SDK keyword arguments as the network sees them. Anthropic's Bedrock client moves the model into
    the URL and adds the Bedrock API version (`anthropic.lib.bedrock._client._prepare_options`)."""
    body = {k: v for k, v in kwargs.items() if k not in ("timeout", "extra_headers", "extra_body")
            and not k.startswith("_")}
    body.update(kwargs.get("extra_body") or {})
    if bedrock_messages:
        body.pop("model", None)
        body["anthropic_version"] = "bedrock-2023-05-31"
    for key in [k for k in body if k.startswith("__bedrock_")]:
        body.pop(key)
    out: dict[str, Any] = {"body": body, "headers": dict(kwargs.get("extra_headers") or {})}
    if "timeout" in kwargs:
        out["timeout"] = kwargs["timeout"]
    return out


# Values that differ per run or per release, masked on both sides as `main`'s test does.
VOLATILE = ((re.compile(r"client=hermes-client-v[^\"]*"), "client=hermes-client-v<VERSION>"),
            (re.compile(r'"promptId": "[0-9a-f-]{36}"'), '"promptId": "<UUID>"'),
            (re.compile(r"hermes-agent/[^\" ]*"), "hermes-agent/<VERSION>"),
            (re.compile(r"HermesAgent/[^\" ]*"), "HermesAgent/<VERSION>"))


def _scrub(value: Any) -> Any:
    text = json.dumps(value, sort_keys=True)
    for pattern, replacement in VOLATILE:
        text = pattern.sub(replacement, text)
    return json.loads(text)


def _ours(route_request: RouteRequest, chat: ChatRequest, want: Mapping[str, Any], *, streamed: bool = False
          ) -> dict[str, Any]:
    route = resolve(route_request, {})
    sent = build_request(route, chat)
    body = _scrub(sent.body)
    if not streamed:
        for key in STREAM_KEYS:
            body.pop(key, None)
    headers = {k: v for k, v in sent.headers if k in want.get("headers", {})}
    out: dict[str, Any] = {"body": body, "headers": headers}
    if "timeout" in want:
        out["timeout"] = sent.timeout.total
    return out


def _request(provider: str, model: str, base_url: str | None, reasoning: Reasoning | None, *,
             purpose: str = "main", task: str | None = None, config: Mapping[str, Any] | None = None) -> RouteRequest:
    return RouteRequest(provider=provider, model=model, base_url=base_url or "", api_key="sk-tes...0000",
                        reasoning=reasoning, purpose=purpose, task=task, config=config or {})


def _rows(key: str, cell: Mapping[str, Any]) -> list[tuple[str, dict[str, Any], dict[str, Any]]]:
    """(row label, wanted projection, our projection) for each recorded row of *cell*."""
    if "network" in cell:
        return _network_rows(key, cell)
    if key.startswith("compat:"):
        return _compat_rows(cell)
    if key.startswith("stream:"):
        return _stream_rows(key, cell)
    if key.startswith("aux:"):
        return _aux_rows(cell)
    provider = "" if key.startswith("base-url:") else str(cell.get("provider") or key)
    max_tokens = (cell.get("agent_kwargs") or {}).get("max_tokens")
    rows = []
    for label, kwargs in cell.items():
        if label in META:
            continue
        bedrock_messages = cell.get("api_mode") == "anthropic_messages" and "bedrock-runtime." in cell["base_url"]
        want = _project(kwargs, bedrock_messages=bedrock_messages)
        route_request = _request(provider, cell["model"], cell["base_url"], REASONING[label])
        rows.append((label, want, _ours(route_request, ChatRequest(MESSAGES, TOOLS, session_id=SESSION,
                                                                    max_tokens=max_tokens), want)))
    return rows


def _stream_rows(key: str, cell: Mapping[str, Any]) -> list[tuple[str, dict[str, Any], dict[str, Any]]]:
    attrs = cell.get("agent_attrs") or {}
    route_request = _request(cell["provider"], cell["model"], cell["base_url"], None)
    if cell["provider"] == "llamacpp":
        # `main`'s "llamacpp" agent is the llama-server it manages; its config name resolves to custom.
        route_request = dataclasses.replace(route_request, provider="custom", local_runtime=True)
    route = resolve(route_request, {})
    if attrs.get("_stream_options_unsupported"):
        route = route.without_stream_usage()
    sent = build_request(route, ChatRequest(MESSAGES, TOOLS, session_id=SESSION))
    base = build_request(route, ChatRequest(MESSAGES, TOOLS, session_id=SESSION), stream=False)
    added = {k: v for k, v in sent.body.items() if k not in base.body or base.body[k] != v}
    want_added = dict(cell["added"])
    want_extra = want_added.pop("extra_body", {})
    want = {"added": {k: v for k, v in want_added.items() if k != "timeout"} | want_extra,
            "timeout": _httpx_timeout(want_added["timeout"]), "removed": cell["removed"]}
    timeout = sent.timeout
    ours = {"added": json.loads(json.dumps(added)), "removed": sorted(set(base.body) - set(sent.body)),
            "timeout": {"connect": timeout.connect, "read": timeout.read, "write": timeout.total}}
    return [("added", want, ours)]


def _network_rows(key: str, cell: Mapping[str, Any]) -> list[tuple[str, dict[str, Any], dict[str, Any]]]:
    """Cells recorded as the request on the network (`contracts/intended`, REASONS.md): `main`'s native
    Gemini client builds its body from the chat-shaped kwargs `main`'s snapshot records, so those kwargs
    are not what Google receives; the intended cell holds what that client sent."""
    max_tokens = (cell.get("agent_kwargs") or {}).get("max_tokens")
    options = cell.get("aux_options") or {}
    rows = []
    for label, want in cell["network"].items():
        if key.startswith("aux:"):
            # A side task through `main`'s adapters (they stream on the Messages and Responses wires).
            route = resolve(_request(cell["provider"], cell["model"], cell["base_url"], REASONING[label],
                                     purpose="auxiliary", task=options.get("task"),
                                     config=_yaml(options.get("config"))), {})
            chat = ChatRequest(MESSAGES, TOOLS, session_id="aux-snapshot", temperature=0.3, max_tokens=1024,
                               timeout=seconds(30.0), extra_body=options.get("extra_body"))
            sent = build_request(route, chat, stream=route.api_mode in (ApiMode.ANTHROPIC, ApiMode.RESPONSES))
        else:
            route = resolve(_request(cell["provider"], cell["model"], cell["base_url"], REASONING.get(label)), {})
            sent = build_request(route, ChatRequest(MESSAGES, TOOLS, session_id=SESSION, max_tokens=max_tokens),
                                 stream=key.startswith("stream:"))
        names = {name.lower() for name in want["headers"]}
        recorded = want["timeout"]  # a float is one value for every phase; a string an httpx.Timeout
        ours = {"method": sent.method, "url": sent.url, "body": sent.body,
                "headers": {k.lower(): v for k, v in sent.headers if k.lower() in names},
                "timeout": sent.timeout.total if isinstance(recorded, float) else {
                    "connect": sent.timeout.connect, "read": sent.timeout.read, "write": sent.timeout.total}}
        wanted = {**want, "timeout": recorded if isinstance(recorded, float) else _httpx_timeout(recorded)}
        rows.append((label, _scrub(wanted), _scrub(ours)))
    return rows


# `main`'s compat cells call its chat-completions builder directly, with provider rows a plugin could
# declare. Each case is the same route here: a provider row with those fields, through the chat wire.
COMPAT_ROWS: dict[str, dict[str, Any]] = {
    "named-hook": {"max_tokens_param": "hook_budget"}, "host-hook": {"max_tokens_param": "hook_budget"},
    "profile-default-cap": {"max_tokens": 456}, "profile-explicit-cap": {"max_tokens": 456},
    "profile-cache-on": {"prompt_cache_key": True}, "legacy-explicit-cache": {"prompt_cache_key": True},
}


def _compat_rows(cell: Mapping[str, Any]) -> list[tuple[str, dict[str, Any], dict[str, Any]]]:
    from hermes.model.wire import chat

    case = cell["case"]

    def prepare(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        # main's PreparedProfile runs between sanitizing and the developer role swap.
        return [{"role": "system", "content": "prepared"}, *messages]

    url = {"direct-cap": "https://api.openai.com/v1", "legacy-openai-cache": "https://api.openai.com/v1",
           "azure-cap": "https://example.openai.azure.com/openai/v1",
           "legacy-lookalike": "https://api.openai.com.attacker.example/v1"}.get(case, "https://llm.example.com/v1")
    model = {"family-cap": "gpt-5-test", "legacy-gpt5": "gpt-5-test", "nonleading-system": "gpt-5-test",
             "profile-prepared": "gpt-5-test", "legacy-codex": "my-codex-model"}.get(case, "my-model")
    messages: tuple[dict[str, Any], ...] = (
        {"role": "system", "content": "stable"}, {"role": "user", "content": "hello"})
    if case in ("nonleading-system", "profile-prepared"):
        messages = ({"role": "user", "content": "hello"}, {"role": "system", "content": "later"})
    max_tokens = 123 if (case.endswith("-cap") and case != "profile-default-cap") or case.endswith("-hook") else None
    extra = {"prompt_cache_key": "x" * 100} if case == "caller-top-cache" else (
        {"prompt_cache_key": "y" * 100} if case == "caller-body-cache" else None)
    route = resolve(_request("", model, url, None), {})
    route = dataclasses.replace(route, api_mode=ApiMode.CHAT, quirks=dataclasses.replace(
        route.quirks, wire=ApiMode.CHAT, **COMPAT_ROWS.get(case, {})))
    request = ChatRequest(messages, TOOLS, session_id="compat-snapshot", max_tokens=max_tokens, extra_body=extra)
    sent = chat.build(route, request, stream=False, prepare=prepare if case == "profile-prepared" else None)
    want = _project({k: v for k, v in cell.items() if k != "case"})
    return [("request", want, {"body": _scrub(sent.body), "headers": {}})]


def _httpx_timeout(text: str) -> dict[str, float]:
    """`Timeout(connect=30.0, read=120.0, write=1800.0, pool=30.0)` as recorded; pool is the SDK's
    connection-pool wait, which a client without a pool does not have."""
    fields = dict(part.split("=") for part in text.removeprefix("Timeout(").removesuffix(")").split(", "))
    return {name: float(fields[name]) for name in ("connect", "read", "write")}


def _aux_rows(cell: Mapping[str, Any]) -> list[tuple[str, dict[str, Any], dict[str, Any]]]:
    options = cell.get("aux_options") or {}
    rows = []
    for label, kwargs in cell.items():
        if label in META:
            continue
        want = _project(kwargs)
        route_request = _request(cell["provider"], cell["model"], cell["base_url"], REASONING[label],
                                 purpose="auxiliary", task=options.get("task"), config=_yaml(options.get("config")))
        chat = ChatRequest(MESSAGES, TOOLS, temperature=0.3, max_tokens=1024, timeout=seconds(30.0),
                           extra_body=options.get("extra_body"))
        rows.append((label, want, _ours(route_request, chat, want)))
    return rows


def _yaml(text: str | None) -> dict[str, Any]:
    if not text:
        return {}
    from ruamel.yaml import YAML

    return json.loads(json.dumps(YAML(typ="safe").load(text)))


def _divergence(want: Any, got: Any, path: str = "") -> str:
    if isinstance(want, dict) and isinstance(got, dict):
        for key in sorted(set(want) | set(got)):
            if key not in got:
                return f"{path}.{key}: missing (want {json.dumps(want[key])[:160]})"
            if key not in want:
                return f"{path}.{key}: unexpected {json.dumps(got[key])[:160]}"
            if want[key] != got[key]:
                return _divergence(want[key], got[key], f"{path}.{key}")
    if isinstance(want, list) and isinstance(got, list) and len(want) == len(got):
        for index, (a, b) in enumerate(zip(want, got, strict=True)):
            if a != b:
                return _divergence(a, b, f"{path}[{index}]")
    return f"{path}: want {json.dumps(want)[:160]} got {json.dumps(got)[:160]}"


def check(key: str, cell: Mapping[str, Any]) -> str | None:
    """None when every row of *cell* matches, else the first divergence."""
    try:
        rows = _rows(key, cell)
    except pytest.skip.Exception as skipped:
        return f"skipped: {skipped}"
    except Exception as error:  # a cell this build cannot build yet
        return f"{type(error).__name__}: {error}"
    for label, want, ours in rows:
        if want != ours:
            return f"{label}{_divergence(want, ours)}"
    return None


CELLS = _cells()


@pytest.mark.parametrize("key", sorted(CELLS))
def test_wire_matches_main(key: str) -> None:
    left = next((provider for provider, cells in LEFT_CORE.items() if key in cells), None)
    if left is not None:
        assert CELLS[key]["provider"] == left and left not in catalog().providers, f"{key}: core serves {left}"
        pytest.skip(f"{left} left core: the google port's tests judge this request")
    problem = check(key, CELLS[key])
    if key in PENDING:
        assert problem is not None, f"{key} matches now: remove it from PENDING"
        pytest.xfail(problem)
    assert problem is None, f"{key}: {problem}"


if __name__ == "__main__":
    failures = {key: problem for key in sorted(CELLS) if (problem := check(key, CELLS[key])) is not None}
    for key, problem in failures.items():
        print(f"{key}: {problem}")
    print(f"MATCH: {len(CELLS) - len(failures)} of {len(CELLS)}")
    sys.exit(0 if not failures else 1)
