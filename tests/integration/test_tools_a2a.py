"""A2A client tools through the actual pinned surface, in a temporary profile with synthetic peers."""

import json
from dataclasses import replace
from pathlib import Path

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from jwt.algorithms import OKPAlgorithm
from tests.integration.standin_http import Reply, StandIn

from hermes.core.config.store import Config
from hermes.core.home import Home
from hermes.core.json import JsonObject, as_object
from hermes.model import ToolCall
from hermes.tools import ConversationState, Status, SurfaceContext, ToolContext, ToolOutcome, build_surface, run_tool
from hermes.tools.a2a import signatures
from hermes.tools.a2a.history import Logs
from hermes.tools.registry.surface import ToolSurface

TOKEN = "fictional-peer-key-001"
TOOLS = {"a2a_discover", "a2a_call", "a2a_history", "a2a_list", "a2a_orchestrate"}


def _ctx(home: Path, peers: dict[str, object] | None = None, **env: str) -> ToolContext:
    config = Config({"a2a_agents": peers or {}, "tools": {"tool_search": {"enabled": False}}})
    return ToolContext(home=Home.at(home), cwd=home, environ={"HOME": str(home), "HERMES_HOME": str(home), **env},
                       config=config, session_id="a2a", platform="cli", state=ConversationState())


def _surface(ctx: ToolContext, enabled: tuple[str, ...] = ("a2a",)) -> ToolSurface:
    return build_surface(SurfaceContext("cli", "model", "custom", False, ctx.config, ctx.environ,
                                        enabled_toolsets=enabled))


def _run(ctx: ToolContext, tool: str, **params: object) -> ToolOutcome:
    return run_tool(ToolCall("id", tool, json.dumps(params)), _surface(ctx), ctx).outcome


def test_a2a_exposure_needs_profile_opt_in_and_toolset(tmp_path: Path) -> None:
    empty = _ctx(tmp_path)
    assert not TOOLS.intersection(_surface(empty, ("all",)).names)
    for ctx in (_ctx(tmp_path, A2A_PORT="9999"), _ctx(tmp_path, {"a": {"url": "https://example.invalid"}}),
                replace(empty, config=Config({"platforms": {"a2a": {"enabled": True}}}))):
        assert TOOLS.issubset(_surface(ctx).specs)
        assert not TOOLS.intersection(_surface(ctx, ("web",)).specs)
    assert "unknown agent" in _run(_ctx(tmp_path, A2A_PORT="9999"), "a2a_call", name="n", text="t").content


def test_history_skips_owner_and_malformed_lines_and_is_profile_scoped(tmp_path: Path) -> None:
    logs = Logs(tmp_path)
    logs.stamp("ctx", "secret-owner")
    logs.append("ctx", "agent", "first", "task")
    with logs.conversation("ctx").open("ab") as out:
        out.write(b"\xff\n[]\n")
    logs.append("ctx", "user", "last", "task2")
    ctx = _ctx(tmp_path, A2A_PORT="9999")
    history = _run(ctx, "a2a_history", contextId="ctx").content
    assert history == "Conversation ctx (last 2 messages):\n[agent] first\n[user] last"
    assert "first" not in _run(ctx, "a2a_history", context_id="ctx", limit=1).content
    assert _run(ctx, "a2a_history", context_id="../ctx").status == Status.ERROR
    other = _ctx(tmp_path / "other", A2A_PORT="9999")
    assert _run(other, "a2a_history", context_id="ctx").content.startswith("No persisted")


def _signed(name: str) -> tuple[JsonObject, str]:
    private = Ed25519PrivateKey.generate()
    jwk = json.loads(OKPAlgorithm.to_jwk(private.public_key()))
    card = {"name": name, "description": "Weather · Paris"}
    data = json.dumps(card, separators=(",", ":"), ensure_ascii=False, sort_keys=True).encode()
    token = jwt.api_jws.encode(data, private, algorithm="EdDSA", headers={"kid": "same-kid"})
    header, _, signature = token.split(".")
    return {**card, "signatures": [{"protected": header, "signature": signature}]}, json.dumps({
        "keys": [{"kid": "same-kid", **jwk}]})


def test_signature_requires_cryptographic_match_even_for_identical_kid(tmp_path: Path) -> None:
    card, key = _signed("trusted")
    forged, _ = _signed("forged")
    path = tmp_path / "keys.json"
    path.write_text(key)
    for value in (str(path), key):
        env = {"A2A_TRUSTED_SIGNERS": value}
        signatures.verify(card, env, tmp_path)
        signatures.verify({}, env, tmp_path)
        for bad in (forged, {**card, "url": "https://invalid.example"}, {**card, "nested": [1.0]}):
            with pytest.raises(signatures.Rejected):
                signatures.verify(as_object(bad), env, tmp_path)
        with pytest.raises(signatures.Rejected):
            signatures.verify({}, {**env, "A2A_REQUIRE_CARD_SIGNATURE": "true"}, tmp_path)


def test_discover_then_authenticated_exchange_recall_and_redaction(tmp_path: Path) -> None:
    with StandIn() as api:
        url = api.url
        ctx = _ctx(tmp_path, {"weather": {"url": url, "auth": {"type": "bearer", "token": TOKEN},
                                         "capabilities": ["weather"], "tenant": "fallback"}},
                   OTHER_API_KEY="fictional-other-key")
        api.routes["/.well-known/agent.json"] = Reply({
            "name": "weather", "skills": [{"name": "wind"}], "url": url + "/legacy",
            "supportedInterfaces": [{"protocolBinding": "JSONRPC", "protocolVersion": "1.0",
                                     "url": url + "/rpc", "tenant": "europe"}]})
        api.routes["POST /rpc"] = Reply({"result": {"task": {"contextId": "ctx", "status": {
            "state": "TASK_STATE_INPUT_REQUIRED", "message": {"parts": [{"text": "Which city?"}]}}}}})
        discovered = _run(ctx, "a2a_discover", url=url)
        assert "Agent: weather" in discovered.content and "wind" in discovered.content
        assert "authorization" not in api.requests[-1].headers
        sent = _run(ctx, "a2a_call", agent_name="weather", task="mail me@example.org fictional-other-key",
                    contextId="ctx")
        assert sent.status == Status.OK and "Which city?" in sent.content and "context_id 'ctx'" in sent.content
        req = api.requests[-1]
        assert req.path == "/rpc" and req.headers["authorization"] == f"Bearer {TOKEN}"
        assert req.headers["a2a-version"] == "1.0"
        assert [r.path for r in api.requests[:2]] == ["/.well-known/agent-card.json", "/.well-known/agent.json"]
        params = req.json()["params"]
        assert params["tenant"] == "europe" and params["message"]["contextId"] == "ctx"
        assert params["message"]["role"] == "ROLE_USER" and "contextId" not in params
        assert b"me@example" not in req.body and b"fictional-other-key" not in req.body
        api.routes["POST /rpc"] = Reply({"result": {"artifacts": [{"parts": [{"kind": "text", "text": "clear"}]}],
                                             "status": {"message": {"parts": [{"text": "unready"}]}}}})
        assert _run(ctx, "a2a_call", agent="weather", message="Paris", context_id="ctx").content.endswith("clear")
    listing = _run(ctx, "a2a_list").content
    assert TOKEN not in listing and "2 in / 2 out" in listing and "ctx" in listing and "caps: weather" in listing
    history = _run(replace(ctx, state=ConversationState()), "a2a_history", context_id="ctx").content
    assert "[user] Paris\n[agent] clear" in history and "[redacted-email]" in history
    assert "fictional-other-key" not in history and "me@example" not in (tmp_path / "a2a_audit.jsonl").read_text()


def test_untrusted_card_checked_before_audit_or_post(tmp_path: Path) -> None:
    _, key = _signed("trusted")
    forged, _ = _signed("forged")
    with StandIn() as api:
        ctx = _ctx(tmp_path, A2A_PORT="9900", A2A_TRUSTED_SIGNERS=key, A2A_REQUIRE_CARD_SIGNATURE="yes")
        assert "could not be fetched" in _run(ctx, "a2a_call", agent=api.url, message="hello").content
        api.routes["/.well-known/agent-card.json"] = Reply(forged)
        assert "refusing the Agent Card" in _run(ctx, "a2a_discover", url=api.url).content
        assert "no signature verified" in _run(ctx, "a2a_call", agent=api.url, message="hello").content
        assert all(req.method == "GET" for req in api.requests)
    assert not (tmp_path / "a2a_audit.jsonl").exists()


def test_peer_credentials_never_follow_card_or_redirect(tmp_path: Path) -> None:
    with StandIn() as api, StandIn() as rpc:
        ctx = _ctx(tmp_path, {"p": {"url": api.url, "auth": {"type": "bearer", "token": TOKEN}}},
                   HERMES_ALLOW_PRIVATE_URLS="true")
        api.routes["/.well-known/agent-card.json"] = Reply({"url": rpc.url + "/call"})
        rpc.routes["/call"] = Reply({"result": {"message": {"parts": [{"text": "ok"}]}}})
        assert _run(ctx, "a2a_call", agent="p", message="greet").status == Status.OK
        assert api.requests[-1].headers["authorization"] == f"Bearer {TOKEN}"
        assert len(rpc.requests) == 1 and "authorization" not in rpc.requests[0].headers
        api.routes["/.well-known/agent-card.json"] = Reply({"url": api.url + "/rpc"})
        api.routes["/rpc"] = Reply("", 307, {"Location": rpc.url + "/elsewhere"})
        assert "HTTP 307" in _run(ctx, "a2a_call", agent="p", message="again").content
        assert len(rpc.requests) == 1
        for status in (401, 403, 429):
            api.routes["/rpc"] = Reply(TOKEN, status)
            result = _run(ctx, "a2a_call", agent="p", message="again")
            assert result.status == Status.ERROR and f"HTTP {status}" in result.content and TOKEN not in result.content


def test_orchestrate_handles_failures_and_stable_results(tmp_path: Path) -> None:
    with StandIn() as api:
        ctx = _ctx(tmp_path, {p: {"url": f"{api.url}/{p}", "capabilities": ["write"] if p != "x" else []}
                              for p in ("b", "x", "a", "bad")})
        for name, answer in (("a", "short"), ("b", "longest answer")):
            api.routes[f"POST /{name}"] = Reply({"result": {"parts": [{"text": answer}]}})
        api.routes["POST /bad"] = Reply({"error": {"message": "busy"}})
        args = {"capability": "write", "message": "hello"}
        all_peers = _run(ctx, "a2a_orchestrate", **args)
        assert "3 peer(s)" in all_peers.content and "busy" in all_peers.content
        assert all_peers.content.index("--- a") < all_peers.content.index("--- b")
        assert _run(ctx, "a2a_orchestrate", **args, mode="best").content == "[best: b]\nlongest answer"
        first = _run(ctx, "a2a_orchestrate", **args, mode="first")
        assert first.content in ("[first: a]\nshort", "[first: b]\nlongest answer")
        assert not any(r.path.startswith("/x") for r in api.requests)
