"""Desktop connector verbs through the actual JSON-RPC dispatcher with scripted HTTP responses."""

import json
from collections.abc import Generator
from pathlib import Path
from queue import Queue

import pytest
from tests.integration.test_tools_connectors import GATEWAY, PORTAL, Script, _account

from hermes.rpc.host import start
from hermes.rpc.server import Connection
from hermes.tools.net import Http, Response

CATALOG = {"connectors": [{"slug": "docs", "name": "Documents", "category": "Office", "description": "Read files"}]}
BEFORE = {"connector": "docs", "connection_id": "doc-1", "label": "Work", "alias": "project",
          "status": "active", "retired": False}


class Desktop(Script):
    def __init__(self, root: Path) -> None:
        super().__init__(root)
        self.app = start(self.ctx.home, recover=False)
        self.replies: Queue[str] = Queue()
        self.connection = Connection(self.replies.put, client="desktop", ready=True)

    def rpc(self, name: str, *, error: str | None = None, **params: object) -> dict:
        body = {"jsonrpc": "2.0", "id": 1, "method": "connectors." + name, "params": params}
        self.app.dispatcher.receive(self.connection, json.dumps(body))
        reply = self.replies.get(timeout=8)
        assert self.bearer not in reply
        result = json.loads(reply)
        if error:
            assert result["error"]["data"]["kind"] == error, result
            return result["error"]
        assert "result" in result, result
        return result["result"]


@pytest.fixture
def desk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[Desktop]:
    for key in ("TOOL_GATEWAY_USER_TOKEN", "TOOL_GATEWAY_DOMAIN", "CONNECTOR_GATEWAY_URL"):
        monkeypatch.delenv(key, raising=False)
    service = Desktop(tmp_path)
    monkeypatch.setattr(Http, "request", service.send)
    try:
        yield service
        assert not service.routes
    finally:
        service.app.close()


def test_anonymous_page_is_passive_even_when_browsing(desk: Desktop, monkeypatch: pytest.MonkeyPatch) -> None:
    auth = desk.ctx.home / "auth.json"
    auth.unlink()
    assert desk.rpc("list")["access"] == "setup"
    assert not auth.exists()

    def public(_http: Http, method: str, url: str, *, headers: dict, redirects: int, **_kw: object) -> Response:
        assert (method, url) == ("GET", PORTAL + "/catalog/public")
        assert "Authorization" not in headers and redirects == 0
        return Response(200, {}, json.dumps(CATALOG).encode(), url)

    monkeypatch.setattr(Http, "request", public)
    assert desk.rpc("list", public=True)["connectors"][0]["name"] == "Documents"
    desk.rpc("connect", connector="docs", error="unsupported")
    assert not auth.exists()


def test_accounts_survive_metadata_failure_and_an_alias_cannot_retarget_a_delete(desk: Desktop) -> None:
    desk.queue(GATEWAY + "?limit=50", {"items": [{"connector": "docs", "connected": True}]}, method="GET")
    desk.queue(PORTAL + "/catalog", {}, method="GET", status=503)
    desk.queue(PORTAL + "/accounts", {"accounts": [_account()]}, method="GET")
    snapshot = desk.rpc("list")
    assert snapshot["accounts"] == [BEFORE] and snapshot["notice"]
    assert snapshot["connectors"][0]["connected"]
    desk.queue(PORTAL + "/accounts", {"accounts": [_account(connectionId="another")]}, method="GET")
    desk.rpc("accounts.remove", before=BEFORE, error="conflict")
    desk.queue(PORTAL + "/accounts", {"accounts": [_account()]}, method="GET")
    desk.queue(PORTAL + "/accounts/doc-1", _account(alias="new"), method="PATCH")
    assert desk.rpc("accounts.rename", before=BEFORE, alias="new")["ok"]
    desk.queue(PORTAL + "/accounts", {"accounts": [_account(alias="new")]}, method="GET")
    desk.queue(PORTAL + "/accounts/doc-1", _account(status="removed"), method="DELETE")
    assert desk.rpc("accounts.remove", before={**BEFORE, "alias": "new"})["ok"]


def test_sign_in_watches_account_not_connector(desk: Desktop) -> None:
    desk.queue(PORTAL + "/accounts", {"accounts": [_account()]}, method="GET")
    address = "https://auth.example.test/sign-in"
    desk.queue(GATEWAY + "/connections", {"results": [_account(status="initiated", connectUrl=address)]})
    first = desk.rpc("connect", connector="docs", repair=BEFORE)
    assert first["state"] == "pending" and first["url"] == address
    assert desk.payloads[-1]["initiator"] == "desktop_page" and desk.payloads[-1]["connectionId"] == "doc-1"
    assert desk.payloads[-1]["returnTo"] == "hermes-desktop" and desk.payloads[-1]["op"]
    for code, row, expected in ((404, {}, "pending"), (200, _account(), "connected"),
                                (200, _account(status="expired"), "failed")):
        desk.queue(GATEWAY + "/accounts/doc-1", row, method="GET", status=code)
        assert desk.rpc("operation.status", connector="docs", connection_id="doc-1")["state"] == expected
    desk.queue(GATEWAY + "/accounts/doc-1", _account(connector="mail"), method="GET")
    desk.rpc("operation.status", connector="docs", connection_id="doc-1", error="conflict")


def test_policy_preserves_siblings_and_refuses_stale_changes(desk: Desktop) -> None:
    rules = {"mode": "deny", "disabledConnectors": ["other"]}
    policy = {"layers": [{"kind": "member", "body": rules}], "effective": {**rules, "revision": "v1"}}
    desk.queue(PORTAL + "/policy", policy, method="GET")
    desk.queue(PORTAL + "/docs/tools", {"connector": "docs", "tools": [{"slug": "DOCS_LIST"}]}, method="GET")
    settings = desk.rpc("tools", connector="docs")
    assert settings["revision"] == "v1" and settings["enabled"] and settings["tools"][0]["slug"] == "DOCS_LIST"
    desk.queue(PORTAL + "/policy", policy, method="GET")
    change = {"kind": "tools", "disabled": ["DOCS_LIST"]}
    desk.rpc("policy.set", connector="docs", revision="old", change=change, error="conflict")
    desk.queue(PORTAL + "/policy", policy, method="GET")
    desk.queue(PORTAL + "/policy", {"revision": "v2"}, method="PUT")
    assert desk.rpc("policy.set", connector="docs", revision="v1", change=change)["ok"]
    assert desk.payloads[-1] == {"scope": "member", "disabledConnectors": ["other"], "tools": {"docs": ["DOCS_LIST"]}}
