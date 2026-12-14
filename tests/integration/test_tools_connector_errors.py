"""Single-call and older hosted gateways, with no external providers or real tokens."""

from dataclasses import replace
from pathlib import Path

import pytest
from tests.integration.test_tools_connectors import GATEWAY, SCHEMA, TOOL, Script

from hermes.model import Stop
from hermes.model.cancel import Cancelled
from hermes.tools.connectors.gateway import Client
from hermes.tools.net import Http, Response

SCHEMAS = {"schemas": {"DOCS_LIST": SCHEMA}}
SUCCESS = {"result": {"data": {"total": 1}}}
URL = "https://auth.example.test/finish?id=synthetic"


class Provider(Script):
    retry: str = ""

    def send(self, method: str, url: str, **kwargs) -> Response:
        reply = super().send(method, url, **kwargs)
        if reply.status == 429 and self.retry:
            return replace(reply, headers={"retry-after": self.retry})
        return reply


@pytest.fixture
def service(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Provider:
    provider = Provider(tmp_path)
    monkeypatch.setattr(Http, "request", provider.send)
    return provider


@pytest.mark.parametrize("code", ("ALIAS_UNKNOWN", "ALIAS_REQUIRED"))
def test_account_choice_and_selection_travel_as_arguments(service: Provider, code: str) -> None:
    service.queue(GATEWAY + "/schemas", SCHEMAS)
    choices = {"kind": "account_choice", "accounts": ["work", "personal"]}
    denial = {"code": code, "message": "Choose your account.", "hint": "Use connector_alias.",
              "requestId": "transport-only", "details": {**choices, "other": "transport-only"}}
    service.queue(GATEWAY + "/execute", denial, status=422)
    data = service.call(TOOL, folder="inbox")
    error = data["results"][0]["error"]
    assert error == {"code": code, "message": "Choose your account.", "connector": "docs", "family": "product",
                     "hint": "Use connector_alias.", "details": choices}
    assert "transport-only" not in str(data)
    service.queue(GATEWAY + "/schemas", SCHEMAS)
    service.queue(GATEWAY + "/execute", {"result": {"data": "done", "account": "work"}})
    result = service.call(TOOL, folder="inbox", connector_alias="work")
    assert result["results"][0]["account"] == "work" and len(service.keys) == 2
    call = service.payloads[-1]["call"]
    assert call["arguments"]["connector_alias"] == "work" and "account" not in call


@pytest.mark.parametrize("code", ("CONNECTION_REQUIRED", "CONNECTION_EXPIRED"))
def test_link_only_for_main_agent(service: Provider, code: str) -> None:
    for delegated in (False, True):
        service.ctx = replace(service.ctx, delegated_for="cli" if delegated else None)
        service.queue(GATEWAY + "/schemas", SCHEMAS)
        service.queue(GATEWAY + "/execute", {"code": code, "message": "Authorization needed.",
                                             "connectUrl": URL, "connectionId": "doc-1"}, status=409)
        error = service.call(TOOL, folder="inbox")["results"][0]["error"]
        assert error["code"] == code
        if delegated:
            assert "doc-1" not in str(error) and URL not in str(error)
        else:
            assert error["connect_url"] == URL and error["connection_id"] == "doc-1"
            assert ("reconnect" in error["hint"]) == (code == "CONNECTION_EXPIRED")


def test_alias_details_need_a_known_type_and_matching_code(service: Provider) -> None:
    for code, kind in (("UNKNOWN", "account_choice"), ("ALIAS_UNKNOWN", "something_else")):
        service.queue(GATEWAY + "/schemas", SCHEMAS)
        service.queue(GATEWAY + "/execute", {"code": code, "family": "product", "message": "Choose",
                                             "details": {"kind": kind, "accounts": ["a"]}}, status=422)
        error = service.call(TOOL, folder="x")["results"][0]["error"]
        assert error["code"] == code and "details" not in error


@pytest.mark.parametrize("status", [502, 503, 504, 429])
def test_retry_with_one_key(service: Provider, status: int) -> None:
    service.retry = "0"
    service.queue(GATEWAY + "/schemas", SCHEMAS)
    service.queue(GATEWAY + "/execute", {"code": "PROVIDER_ERROR"}, status=status)
    service.queue(GATEWAY + "/execute", SUCCESS)
    assert service.call(TOOL, folder="x")["success_count"] == 1
    assert len(service.keys) == 2 and len(set(service.keys)) == 1
    assert service.payloads[-2] == service.payloads[-1]


@pytest.mark.parametrize("delay", ["", "31", "-1", "nan"])
def test_no_retry_without_a_usable_wait(service: Provider, delay: str) -> None:
    service.retry = delay
    service.queue(GATEWAY + "/schemas", SCHEMAS)
    service.queue(GATEWAY + "/execute", {"code": "PROVIDER_RATE_LIMITED", "message": "Slow down."}, status=429)
    error = service.call(TOOL, folder="x")["results"][0]["error"]
    assert error["family"] == "backend" and error["code"] == "PROVIDER_RATE_LIMITED" and len(service.keys) == 1


def test_stop_while_rate_limited_prevents_reexecution(service: Provider, monkeypatch: pytest.MonkeyPatch) -> None:
    cancel = service.ctx.cancel

    def stop(delay: float) -> bool:
        assert delay == 2.5
        return cancel.set(Stop("stopped during backoff"))

    monkeypatch.setattr(cancel, "wait", stop)
    service.retry = "2.5"
    service.queue(GATEWAY + "/execute", {"code": "PROVIDER_RATE_LIMITED"}, status=429)
    with pytest.raises(Cancelled, match="stopped during backoff"):
        Client.open(service.ctx).execute("docs", "DOCS_LIST", {"folder": "x"})
    assert len(service.keys) == 1


def test_restricted_error_never_retried_or_rendered(service: Provider) -> None:
    service.queue(GATEWAY + "/schemas", SCHEMAS)
    service.queue(GATEWAY + "/execute", {"code": "POLICY_UNAVAILABLE", "message": "do not expose",
                                         "dataUse": {"requires": ["no_training"]}}, status=503)
    service.queue(GATEWAY + "/execute", SUCCESS)
    result = service.call(TOOL, folder="x")
    assert len(service.routes) == 1, "the restricted request was retried"
    assert result["results"][0]["error"]["code"] == "DATA_USE_UNSUPPORTED"
    assert "do not expose" not in str(result) and len(service.keys) == 1


def test_old_array_body_requires_positive_validation_and_is_remembered_within_batch(service: Provider) -> None:
    service.queue(GATEWAY + "/schemas", SCHEMAS)
    service.queue(GATEWAY + "/execute", {"error": "Invalid request body", "issues": [{"path": ["tools"]}]},
                  status=400)
    service.queue(GATEWAY + "/execute", {"results": [{"index": 7, "data": "first"}]})
    service.queue(GATEWAY + "/execute", {"results": [{"error": {"code": "TOOL_NOT_ALLOWED"}}]})
    result = service.call("tool_call", calls=[{"name": TOOL, "arguments": {"folder": folder}}
                                              for folder in ("1", "2")])
    assert result["success_count"] == result["error_count"] == 1
    assert result["results"][0]["response"] == "first" and result["results"][0]["index"] == 0
    assert result["results"][1]["error"]["code"] == "TOOL_NOT_ALLOWED"
    assert service.payloads[2]["tools"] == [service.payloads[1]["call"]]
    assert service.payloads[3]["tools"][0]["arguments"] == {"folder": "2"}
    assert len(set(service.keys)) == 3


def test_validation_of_call_arguments_never_triggers_legacy_fallback(service: Provider) -> None:
    service.queue(GATEWAY + "/schemas", SCHEMAS)
    service.queue(GATEWAY + "/execute", {"code": "INVALID_ARGUMENTS", "message": "Missing tools argument",
                                         "issues": [{"path": ["call", "tools"]}]}, status=400)
    error = service.call(TOOL, folder="x")["results"][0]["error"]
    assert error["code"] == "INVALID_ARGUMENTS" and len(service.keys) == 1


@pytest.mark.parametrize("restricted", [False, True])
def test_vendor_prefix_and_literal_only_on_confirmed_miss(service: Provider, restricted: bool) -> None:
    literal = {**SCHEMA, "tool": "LIST"}
    if restricted:
        literal["dataUse"] = {"requires": ["no_training"]}
    service.queue(GATEWAY + "/schemas", {"schemas": {"DOCS_LIST": SCHEMA, "LIST": literal}})
    service.queue(GATEWAY + "/execute", {"code": "TOOL_NOT_FOUND"}, status=404)
    if not restricted:
        service.queue(GATEWAY + "/execute", SUCCESS)
    result = service.call(TOOL, folder="x")
    assert result["success_count"] == int(not restricted)
    assert [p["call"]["tool"] for p in service.payloads[1:]] == (["DOCS_LIST"] if restricted else ["DOCS_LIST", "LIST"])
