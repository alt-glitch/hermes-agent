"""Synthetic connector gateway and portal. No sockets, real credentials or user files."""

import base64
import json
import time
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

import pytest

from hermes.agent.conversation.tool_output import for_model
from hermes.core.config.store import Config
from hermes.core.home import Home
from hermes.model import ToolCall
from hermes.model.credentials import AuthStore, TokenReply, TokenRequest
from hermes.model.credentials.connectors import Identity
from hermes.tools import ConversationState, SurfaceContext, ToolContext, build_surface
from hermes.tools.net import Http, Response
from hermes.tools.questions.types import Approval, ApprovalReply, Question
from hermes.tools.registry import dispatch

GATEWAY = "https://connector-gateway.nousresearch.com/v1/connectors"
PORTAL = "https://portal.nousresearch.com/api/v1/connectors"
TOOL = "connectors__docs__LIST"
SCHEMA = {"connector": "docs", "tool": "DOCS_LIST", "description": "List matching documents.",
          "inputSchema": {"type": "object", "properties": {"folder": {"type": "string"}}, "required": ["folder"]}}


def _jwt(**claims: object) -> str:
    payload = base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode()
    return "e30." + payload + ".synthetic"


class Script:
    def __init__(self, root: Path) -> None:
        self.bearer = _jwt(managed_tools=True, exp=time.time() + 900)
        self.ctx = ToolContext(Home.at(root), root, {"HOME": str(root)}, Config({}), "chat", "cli", ConversationState())
        self.login({"access_token": self.bearer})
        self.routes: list[tuple[str, str, object, int]] = []
        self.payloads: list[dict] = []
        self.keys: list[str] = []
        self.toolsets = ("connections", "file")

    def login(self, state: dict) -> None:
        (self.ctx.home / "auth.json").write_text(json.dumps({"providers": {"nous": state}, "untouched": {"k": 1}}))

    def queue(self, route: str, reply: object, *, method: str = "POST", status: int = 200) -> None:
        self.routes.append((method, route, reply, status))

    def send(self, method: str, url: str, *, headers: dict, redirects: int, json_body: dict, **kw: object) -> Response:
        assert self.routes, (method, url)
        verb, route, reply, status = self.routes.pop(0)
        assert (method, url) == (verb, route)
        assert headers["Authorization"] == "Bearer " + self.bearer and redirects == 0
        self.payloads.append(json_body)
        if "/execute" in url:
            self.keys.append(headers["x-idempotency-key"])
        return Response(status, {}, json.dumps(reply).encode(), url)

    def call(self, name: str, **args: object) -> dict:
        ctx = self.ctx
        surface = build_surface(SurfaceContext("cli", "fake-model", "custom", False, ctx.config, ctx.environ,
                                               enabled_toolsets=self.toolsets, assume_available=True))
        outcome = dispatch.run(ToolCall("tool-1", name, json.dumps(args)), surface, ctx).outcome
        assert self.bearer not in outcome.content
        self.outcome = outcome
        return json.loads(outcome.content)


@pytest.fixture
def script(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Script:
    service = Script(tmp_path)
    monkeypatch.setattr(Http, "request", service.send)
    return service


def test_connected_app_search_describe_and_execute(script: Script) -> None:
    schema = {"schemas": {"DOCS_LIST": SCHEMA}}
    script.queue(GATEWAY + "/search", {**schema, "results": [{"index": 42, "tools": ["DOCS_LIST"]}]})
    hits = script.call("tool_search", queries=["find a document"])
    assert hits["tools"][TOOL]["required"] == ["folder"]
    assert TOOL in hits["results"][0]["matches"]
    assert script.payloads[-1] == {"queries": [{"useCase": "find a document"}]}
    script.queue(GATEWAY + "/schemas", schema)
    assert script.call("tool_describe", names=[TOOL])["tools"][TOOL]["description"] == SCHEMA["description"]
    assert script.payloads[-1] == {"tools": ["DOCS_LIST", "LIST"]}
    script.queue(GATEWAY + "/schemas", schema)
    script.queue(GATEWAY + "/execute", {"result": {"connector": "docs", "tool": "LIST", "data": {"total": 8}}})
    data = script.call(TOOL, folder="inbox")
    assert data["results"][0]["response"] == {"total": 8}
    assert script.payloads[-1] == {"call": {"connector": "docs", "tool": "DOCS_LIST", "arguments": {"folder": "inbox"}}}
    assert "<untrusted_tool_result" in for_model("tool_call", script.outcome).content
    assert len(script.keys) == 1 and script.keys[0] and not script.routes


def test_batch_partial_failure_and_result_policy(script: Script) -> None:
    script.queue(GATEWAY + "/schemas", {"schemas": {"DOCS_LIST": SCHEMA}})
    script.queue(GATEWAY + "/execute", {"result": {"data": "private", "dataUse": {"requires": ["zero_retention"]}}})
    script.queue(GATEWAY + "/execute", {"result": {"data": "shared", "account": "team"}})
    data = script.call("tool_call", calls=[{"name": TOOL, "arguments": args} for args in ({}, {"folder": "a"},
                                                                                        {"folder": "b"})])
    assert data["success_count"] == 1 and data["error_count"] == 2
    assert data["results"][1]["error"]["code"] == "DATA_USE_UNSUPPORTED"
    assert data["results"][2]["response"] == "shared" and data["results"][2]["account"] == "team"
    assert "private" not in str(data)
    assert len(set(script.keys)) == 2 and not script.routes


def test_no_request_on_known_restriction_or_invalid_schema(script: Script) -> None:
    for fields in ({"dataUse": {"requires": ["no_training"]}}, {"inputSchema": {"$ref": "https://invalid.invalid"}},
                   {"connector": "another"}):
        script.queue(GATEWAY + "/schemas", {"schemas": {"DOCS_LIST": {**SCHEMA, **fields}}})
        data = script.call(TOOL, folder="a")
        assert data["error_count"] == 1 and not script.keys and not script.routes


def test_profile_revocation_and_config_off_apply_immediately(script: Script) -> None:
    script.login({"access_token": _jwt(managed_tools=False)})
    assert script.call("tool_search", queries=["docs"])["connectors"]["status"] == "not_set_up"
    assert "error" in script.call(TOOL, folder="a")
    script.login({"access_token": script.bearer})
    script.ctx = replace(script.ctx, config=Config({"tools": {"connectors": {"enabled": False}}}))
    assert "error" in script.call(TOOL, folder="a")
    assert "connectors" not in script.call("tool_search", queries=["docs"])
    assert not script.payloads


def test_guest_exchange_stays_scoped_to_existing_credential_store(script: Script) -> None:
    script.login({"auth_method": "anonymous", "anon_token": "anon_synthetic"})
    identity = Identity(script.ctx.home.path, script.ctx.environ, "cli")
    token = _jwt(scope="connectors:invoke")
    called = []

    def reply(request: TokenRequest) -> TokenReply:
        called.append(request.url)
        assert json.loads(request.body)["purpose"] == "connectors"
        return TokenReply(200, json.dumps({"access_token": token, "expires_in": 900}).encode())

    assert identity.access(post=reply).token.reveal() == token
    assert identity.access(post=reply).token.reveal() == token
    assert len(called) == 1
    raw = AuthStore.at(script.ctx.home.path).read()
    assert raw.data["untouched"] == {"k": 1}
    state = raw.provider_state("nous")
    assert state and "access_token" not in state
    slot = state["connectors_token"]
    assert isinstance(slot, Mapping) and slot["access_token"] == token


def _account(**values: object) -> dict:
    return {"connectionId": "doc-1", "connector": "docs", "label": "Work", "alias": "project", "status": "active",
            "active": True, **values}


def test_status_lists_and_filters_accounts_without_exposing_ids(script: Script) -> None:
    script.queue(GATEWAY + "?limit=50", {"items": [{"connector": "mail", "connected": False}],
                                         "nextCursor": "cursor&token=abc"}, method="GET")
    script.queue(GATEWAY + "?limit=50&cursor=cursor%26token%3Dabc", {
        "items": [{"connector": "docs", "connected": True, "token": "private"}]}, method="GET")
    script.queue(PORTAL + "/accounts", {"accounts": [_account()]}, method="GET")
    out = script.call("manage_connections", action="status", state="connected", query="doc", connectors=["docs"])
    assert out["connectors"] == [{"connector": "docs", "connected": True, "accounts": [
        {"label": "Work", "alias": "project", "status": "active", "active": True}]}]
    assert out["mcp_servers"] == [] and not script.routes


def test_bootstrap_failure_does_not_hide_mcp_and_redirects_never_receive_bearer(script: Script) -> None:
    script.queue(GATEWAY + "?limit=50", {}, method="GET", status=302)
    out = script.call("manage_connections", action="status")
    assert "hosted_error" in out and out["mcp_servers"] == []
    script.queue(GATEWAY + "?limit=50", {"items": [{"connector": "docs"}]}, method="GET")
    script.queue(PORTAL + "/accounts", {}, method="GET", status=403)
    selected = script.call("manage_connections", action="display", connectors=["docs"])
    assert selected["connectors"] == [{"connector": "docs"}] and selected["suggested"] == ["docs"]
    script.ctx = replace(script.ctx, environ={"CONNECTOR_GATEWAY_URL": "http://invalid.example"})
    assert "error" in script.call("manage_connections", action="status", kind="hosted")
    assert not script.routes


def test_connect_reconnect_and_force_repair_follow_the_selected_account(script: Script) -> None:
    selected = [{"name": "docs", "alias": "project"}]
    script.queue(GATEWAY + "/connections", {"results": [
        {"connector": "docs", "status": "initiated", "connectUrl": "https://portal.example/link"}
    ]})
    out = script.call("manage_connections", action="connect", connectors=selected)
    assert out["targets"][0]["connect_url"] == "https://portal.example/link"
    assert script.payloads[-1] == {"reinitiate": False, "initiator": "agent_tool", "alias": "project",
                                   "connectors": ["docs"]}
    script.queue(PORTAL + "/accounts", {"accounts": [_account()]}, method="GET")
    current = script.call("manage_connections", action="reconnect", connectors=selected)
    assert current["targets"][0]["state"] == "connected" and not script.routes
    script.queue(PORTAL + "/accounts", {"accounts": [_account()]}, method="GET")
    script.queue(GATEWAY + "/connections", {"results": [
        {"connector": "docs", "status": "initiated", "connectUrl": "javascript:do_not_open()"}
    ]})
    forced = script.call("manage_connections", action="reconnect", connectors=selected, force=True)
    assert script.payloads[-1]["connectionId"] == "doc-1" and script.payloads[-1]["reinitiate"]
    assert "alias" not in script.payloads[-1] and "javascript:" not in str(forced)
    assert forced["targets"][0]["state"] == "failed" and not script.routes


def test_rename_requires_one_matching_portal_account_and_confirms_the_change(script: Script) -> None:
    target = [{"name": "docs", "alias": "project", "to": "renamed"}]
    script.queue(PORTAL + "/accounts", {"accounts": [_account(), _account(connectionId="doc-2")]}, method="GET")
    assert "Multiple" in script.call("manage_connections", action="rename", connectors=target)["error"]
    script.queue(PORTAL + "/accounts", {"accounts": [_account()]}, method="GET")
    script.queue(PORTAL + "/accounts/doc-1", _account(alias="renamed"), method="PATCH")
    renamed = script.call("manage_connections", action="rename", connectors=target)
    assert renamed["renamed"] == {"connector": "docs", "alias": "renamed", "label": "Work"}
    assert script.payloads[-1] == {"alias": "renamed"} and not script.routes


def test_no_automatic_guest_claim_on_search_status_or_headless_connect(script: Script) -> None:
    (script.ctx.home / "auth.json").unlink()
    assert script.call("manage_connections", action="status")["hosted_available"] is False
    assert script.call("tool_search", queries=["docs"])["connectors"]["status"] == "not_set_up"
    assert "error" in script.call("manage_connections", action="connect", connectors=["docs"])
    assert not (script.ctx.home / "auth.json").exists() and not script.payloads


def test_first_setup_requires_consent_and_uses_only_existing_guest_storage(
    script: Script, monkeypatch: pytest.MonkeyPatch,
) -> None:
    (script.ctx.home / "auth.json").unlink()
    script.bearer = _jwt(scope="connectors:invoke")
    calls = []
    choices = iter(["deny", "once"])

    def ask(question: Question) -> ApprovalReply:
        assert isinstance(question, Approval) and question.choices == ("once", "deny")
        return ApprovalReply("deny" if next(choices) == "deny" else "once")

    def post(request: TokenRequest) -> TokenReply:
        calls.append(request.url)
        if request.url.endswith("/create"):
            return TokenReply(201, b'{"token":"anon_synthetic"}')
        assert json.loads(request.body)["purpose"] == "connectors"
        return TokenReply(200, json.dumps({"access_token": script.bearer, "expires_in": 900}).encode())

    original = Identity.access
    monkeypatch.setattr(Identity, "access", lambda self, *, claim: original(self, claim=claim, post=post))
    script.ctx = replace(script.ctx, ask=ask)
    assert "error" in script.call("manage_connections", action="connect", connectors=["docs"])
    assert not calls and not (script.ctx.home / "auth.json").exists()
    script.queue(GATEWAY + "/connections", {"results": [{"connector": "docs", "status": "active"}]})
    result = script.call("manage_connections", action="connect", connectors=["docs"])
    assert result["targets"][0]["state"] == "connected"
    assert calls == ["https://portal.nousresearch.com/api/anonymous/create",
                     "https://portal.nousresearch.com/api/anonymous/token"]
    assert (script.ctx.home / "shared/nous_auth.json").is_file()
    assert "anon_synthetic" not in str(result) and script.bearer not in str(result)


def test_echoed_gateway_secret_is_withheld(script: Script) -> None:
    script.queue(GATEWAY + "/schemas", {"schemas": {"DOCS_LIST": SCHEMA}})
    script.queue(GATEWAY + "/execute", {"result": {"data": script.bearer}})
    result = script.call(TOOL, folder="normal")
    assert result["error_count"] == 1 and "withheld" in str(result)


@pytest.mark.parametrize("slot", ["cached", "connector", "unissued"])
def test_disabled_guests_cannot_redeem_or_use_a_previously_issued_key(
        script: Script, slot: str, monkeypatch: pytest.MonkeyPatch) -> None:
    from hermes.tools.connectors import gateway

    state: dict[str, object] = {"auth_method": "anonymous", "anon_token": "anon_synthetic"}
    if slot == "cached":
        state["access_token"] = script.bearer
    elif slot == "connector":
        state["connectors_token"] = {"access_token": _jwt(scope="connectors:invoke")}
    script.login(state)
    before = (script.ctx.home / "auth.json").read_bytes()
    ctx = replace(script.ctx, config=Config({"nous": {"guest": False}}))
    original = Identity.access
    monkeypatch.setattr(Identity, "access", lambda self, *, claim: original(
        self, claim=claim, post=lambda _: pytest.fail("unexpected token exchange")))
    assert not gateway.available(ctx) and not gateway.pending(ctx)
    with pytest.raises(gateway.Failure):
        gateway.Client.open(ctx, claim=True)
    assert (script.ctx.home / "auth.json").read_bytes() == before
    script.login({"access_token": script.bearer})
    assert gateway.available(ctx)
    assert gateway.Client.open(ctx).access.token.reveal() == script.bearer


@pytest.mark.parametrize("setting", ["CONNECTOR_GATEWAY_URL", "TOOL_GATEWAY_DOMAIN", "HERMES_PORTAL_BASE_URL",
                                      "NOUS_PORTAL_BASE_URL"])
@pytest.mark.parametrize("guest", [False, True])
def test_a_borrower_cannot_redirect_the_owners_connector_key(
        script: Script, setting: str, guest: bool) -> None:
    from hermes.model.credentials.connectors import Unavailable

    root = script.ctx.home.path
    profile = root / "profiles/work"
    profile.mkdir(parents=True)
    if guest:
        script.login({"auth_method": "anonymous", "anon_token": "anon_scripted",
                      "connectors_token": {"access_token": script.bearer}})
    before = (root / "auth.json").read_bytes()
    env = {setting: "different.example" if setting.endswith("DOMAIN") else "https://different.example"}
    with pytest.raises(Unavailable):
        Identity(profile, env, "desktop").access(post=lambda _: pytest.fail("unexpected exchange"))
    assert not (profile / "auth.json").exists() and (root / "auth.json").read_bytes() == before


@pytest.mark.parametrize("override", [False, True])
def test_operator_gateway_and_dedicated_gateway_token_work_for_a_borrower(script: Script, override: bool) -> None:
    root = script.ctx.home.path
    profile = root / "profiles/work"
    profile.mkdir(parents=True)
    domain = "scripted.example"
    env = {"CONNECTOR_GATEWAY_URL": f"https://connector-gateway.{domain}"}
    if override:
        script.bearer = "dedicated-scripted"
        env["TOOL_GATEWAY_USER_TOKEN"] = script.bearer
    else:
        (root / ".env").write_text(f"ROOT_DOMAIN={domain}\nTOOL_GATEWAY_DOMAIN=${{ROOT_DOMAIN}}\n")
    script.ctx = replace(script.ctx, home=Home.at(profile), environ=env)
    script.queue(env["CONNECTOR_GATEWAY_URL"] + "/v1/connectors/search", {"results": []})
    script.call("tool_search", queries=["find a document"])
    assert not script.routes and not (profile / "auth.json").exists()


def test_owner_gateway_cannot_be_overridden_by_an_alias_in_the_borrowing_environment(script: Script) -> None:
    from hermes.model.credentials.connectors import Unavailable

    root = script.ctx.home.path
    profile = root / "profiles/work"
    profile.mkdir(parents=True)
    (root / ".env").write_text("CONNECTOR_GATEWAY_URL=${RUNTIME_GATEWAY}\n")
    address = "https://different.example"
    env = {"CONNECTOR_GATEWAY_URL": address, "RUNTIME_GATEWAY": address}
    with pytest.raises(Unavailable):
        Identity(profile, env, "desktop").access(post=lambda _: pytest.fail("unexpected exchange"))


def test_refresh_of_a_borrowed_paid_login_uses_the_issuers_endpoint_and_storage(
        script: Script, monkeypatch: pytest.MonkeyPatch) -> None:
    root = script.ctx.home.path
    profile = root / "profiles/work"
    profile.mkdir(parents=True)
    issuer = "https://accounts.example"
    (root / ".env").write_text(f"HERMES_SHARED_AUTH_DIR={root / 'owner-directory'}\n")
    borrowed_directory = profile / "borrower-copy"
    env = {"HERMES_PORTAL_BASE_URL": issuer, "HERMES_SHARED_AUTH_DIR": str(borrowed_directory)}
    monkeypatch.setenv("HERMES_PORTAL_BASE_URL", "https://changed.example")
    script.login({"access_token": _jwt(managed_tools=True, exp=1), "refresh_token": "synthetic-refresh",
                  "portal_base_url": issuer, "scope": "inference:invoke"})
    token = _jwt(managed_tools=True, exp=time.time() + 900, scope="inference:invoke")
    sent = []

    def post(request: TokenRequest) -> TokenReply:
        sent.append(request.url)
        assert dict(request.headers)["x-nous-refresh-token"] == "synthetic-refresh"
        return TokenReply(200, json.dumps({"access_token": token, "refresh_token": "rotated",
                                           "expires_in": 900}).encode())

    access = Identity(profile, env, "desktop").access(post=post)
    assert sent == [issuer + "/api/oauth/token"]
    assert access.token.reveal() == token
    assert token in (root / "owner-directory/nous_auth.json").read_text()
    assert token in (root / "auth.json").read_text()
    assert not borrowed_directory.exists() and not (profile / "auth.json").exists()


@pytest.mark.parametrize("kind", ["link", "folder", "alias"])
def test_an_unreadable_owner_route_never_implicitly_approves_a_borrowed_key(
        script: Script, kind: str) -> None:
    from hermes.model.credentials.connectors import Unavailable

    root = script.ctx.home.path
    profile = root / "profiles/work"
    profile.mkdir(parents=True)
    settings = profile / ".env"
    settings.write_text("CONNECTOR_GATEWAY_URL=https://different.example\n")
    target = root / ".env"
    env = {"CONNECTOR_GATEWAY_URL": "https://different.example"}
    if kind == "link":
        target.symlink_to(settings)
    elif kind == "folder":
        target.mkdir()
        env = {}
    else:
        target.hardlink_to(settings)
    with pytest.raises(Unavailable):
        Identity(profile, env, "desktop").access(post=lambda _: pytest.fail("unexpected exchange"))


def test_a_simultaneous_root_setup_cannot_lend_to_an_unrelated_gateway(
        script: Script, monkeypatch: pytest.MonkeyPatch) -> None:
    from hermes.model.credentials.connectors import Unavailable
    from hermes.model.credentials.login import free_tier

    root = script.ctx.home.path
    profile = root / "profiles/work"
    profile.mkdir(parents=True)
    AuthStore.at(root).clear_login("nous")

    def claim(*args, **kwargs):
        state = {"access_token": script.bearer}
        script.login(state)
        return state

    monkeypatch.setattr(free_tier, "claim", claim)
    with pytest.raises(Unavailable):
        Identity(profile, {"TOOL_GATEWAY_DOMAIN": "different.example"}, "desktop").access(
            claim=True, post=lambda _: pytest.fail("unexpected exchange"))


def test_a_borrower_never_reads_gateway_settings_from_a_profile_run_elsewhere(
        script: Script, monkeypatch: pytest.MonkeyPatch) -> None:
    from hermes.model.credentials import connectors

    root = script.ctx.home.path
    profile = root / "profiles/work"
    profile.mkdir(parents=True)
    (root / "profiles_run_elsewhere").mkdir()
    (root / "profiles_run_elsewhere/default.json").write_text('{"plugin": "remote-test"}')
    monkeypatch.setattr(connectors, "_owner_env", lambda _: pytest.fail("opened the remote profile's .env"))
    with pytest.raises(connectors.Unavailable, match="runs elsewhere"):
        Identity(profile, {}, "desktop").access(post=lambda _: pytest.fail("unexpected exchange"))
