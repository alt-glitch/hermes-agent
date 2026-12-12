"""Profile-owned account setup, credential protection and Command Center through the RPC app."""

import json
import sqlite3
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from tests.integration.test_rpc_settings import Client

from hermes.core.home import Home
from hermes.core.units import seconds
from hermes.model import custom_endpoints
from hermes.model.credentials import signin
from hermes.model.credentials.login import anthropic
from hermes.model.credentials.oauth import TokenReply
from hermes.rpc import assembly
from hermes.rpc import methods as m
from hermes.rpc.handlers import providers
from hermes.rpc.server import Call, Connection
from hermes.store.sessions import open_state


@pytest.fixture(autouse=True)
def user(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    for key in ("ANTHROPIC_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY", "CLAUDE_CONFIG_DIR"):
        monkeypatch.delenv(key, raising=False)


@pytest.fixture
def backend(tmp_path: Path) -> Iterator[Client]:
    client = Client(tmp_path)
    try:
        yield client
    finally:
        client.close()


def test_account_disconnect_keeps_api_keys_cli_credentials_and_parent(tmp_path: Path) -> None:
    home = tmp_path / "profiles" / "writer"
    home.mkdir(parents=True)
    (home / "config.yaml").write_text("auth:\n  adopt_external_logins: false\n")
    owned = {"id": "hermes", "source": "manual:hermes_pkce", "auth_type": "oauth", "access_token": "local-private"}
    kept = [{"id": "cli", "source": "claude_code", "auth_type": "oauth", "access_token": "external-private"},
            {"id": "manual", "source": "manual", "auth_type": "api_key", "access_token": "api-private"}]
    root = tmp_path / "auth.json"
    root.write_text(json.dumps({"credential_pool": {"anthropic": [owned]}}))
    original = root.read_bytes()
    auth = home / "auth.json"
    client = Client(home)
    try:
        listing = client.ok("providers.accounts")
        row = next(a for a in listing["accounts"] if a["id"] == "anthropic")
        assert row["logged_in"] and not row["disconnectable"]
        assert "default profile" in row["disconnect_hint"]
        assert not auth.exists()
        assert client.fails("providers.disconnect", {"id": "anthropic"}) == "conflict"
        auth.write_text(json.dumps({"credential_pool": {"anthropic": [*kept, owned]}}))
        listing = client.ok("providers.accounts")
        assert "private" not in json.dumps(listing)
        row = next(a for a in listing["accounts"] if a["id"] == "anthropic")
        assert row["logged_in"] and row["disconnectable"]
        assert client.fails("providers.disconnect", {"id": "claude-code"}) == "conflict"
        result = client.ok("providers.disconnect", {"id": "anthropic"})
        assert not next(a for a in result["accounts"] if a["id"] == "anthropic")["logged_in"]
        assert json.loads(auth.read_text())["credential_pool"]["anthropic"] == kept
        assert root.read_bytes() == original
    finally:
        client.close()


def test_account_free_tier_and_corrupt_store(tmp_path: Path, backend: Client) -> None:
    path = tmp_path / "auth.json"
    initial = '{"providers":{"nous":{"auth_method":"anonymous","access_token":"demo-guest"}}}'
    path.write_text(initial)
    accounts = backend.ok("providers.accounts")["accounts"]
    assert next(a for a in accounts if a["id"] == "nous")["free_tier"]
    assert backend.fails("providers.disconnect", {"id": "nous"}) == "conflict"
    assert path.read_text() == initial
    path.write_text("{")
    assert backend.fails("providers.accounts") == "conflict"
    assert path.read_text() == "{"


def test_sign_in_paste_wrong_state_retry_cancel_and_stale_poll(backend: Client) -> None:
    user = {"id": "anthropic"}
    assert backend.fails("providers.login", {"id": "unknown"}) == "invalid_params"
    attempt = backend.ok("providers.login", user)["attempt"]
    assert backend.fails("providers.login", user) == "busy"
    assert backend.fails("providers.poll", {"attempt": "stale"}) == "not_found"
    progress = backend.until("providers.poll", lambda p: p["step"]["kind"] == "question", {"attempt": attempt})
    assert progress["step"]["url"].startswith("https://claude.ai/oauth/")
    backend.ok("providers.answer", {"attempt": attempt, "answer": "not-real#wrong-state"})
    progress = backend.until("providers.poll", lambda p: p["step"]["kind"] == "failure", {"attempt": attempt})
    assert progress["step"]["reason"] == "failed" and "not-real" not in json.dumps(progress)
    fresh = backend.ok("providers.login", user)["attempt"]
    assert backend.fails("providers.poll", {"attempt": attempt}) == "not_found"
    assert backend.ok("providers.cancel", {"attempt": fresh})["ok"]
    assert backend.fails("providers.poll", {"attempt": fresh}) == "not_found"


def _question(attempt: signin.Attempt) -> signin.AwaitingAnswer:
    deadline = time.monotonic() + 2
    step = attempt.progress()
    while not isinstance(step, signin.AwaitingAnswer):
        assert step.kind not in signin.TERMINAL and time.monotonic() < deadline, step.kind
        step = attempt.progress(wait=seconds(0.2))
    return step


def test_authorization_code_exchange_and_socket_loss(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    in_flight, release = threading.Event(), threading.Event()

    def exchange(post, fields, timeout):
        if fields["code"] == "late":
            in_flight.set()
            assert release.wait(3)
        assert fields["code"] in ("allow", "late") and fields["code_verifier"]
        return TokenReply(200, b'{"access_token":"private-token","refresh_token":"private-refresh"}', {})

    monkeypatch.setattr(anthropic, "_first_answer", exchange)
    app = assembly.start(Home.at(tmp_path))
    call = Call(Connection(send=lambda text: None), app.services)
    try:
        auth = providers.login(call, m.LoginStart(id="anthropic"))
        ref = m.LoginRef(attempt=auth.attempt)
        assert call.connection.login
        attempt = call.connection.login[1]
        question = _question(attempt)
        step = providers.poll(call, ref).step
        assert isinstance(step, m.LoginQuestion) and step.url == question.url
        state = parse_qs(urlsplit(step.url).query)["state"][0]
        providers.answer(call, m.LoginAnswer(attempt=auth.attempt, answer=f"allow#{state}"))
        assert isinstance(attempt.wait(timeout=seconds(2)), signin.Done)
        assert isinstance(providers.poll(call, ref).step, m.LoginDone)
        assert "private-token" in (tmp_path / "auth.json").read_text()
        assert "private-token" not in repr(providers.accounts(call, m.Empty()))
        again = providers.login(call, m.LoginStart(id="anthropic"))
        pending = call.connection.login[1]
        second = _question(pending)
        state = parse_qs(urlsplit(second.url).query)["state"][0]
        providers.answer(call, m.LoginAnswer(attempt=again.attempt, answer=f"late#{state}"))
        assert in_flight.wait(2)
        app.dispatcher.closed(call.connection)
        release.set()
        assert isinstance(pending.wait(timeout=seconds(2)), signin.Cancelled)
        after = json.loads((tmp_path / "auth.json").read_text())
        assert len(after["credential_pool"]["anthropic"]) == 1
    finally:
        app.close()


def test_probe_corrects_base_checks_transport_and_hides_failure_body(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []

    def reply(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer sample-key"
        path = request.url.path
        seen.append(path)
        if path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "one"}, {"id": "one"}, {"id": "two"}]})
        if path == "/v1/responses":
            return httpx.Response(422, json={})
        if path == "/ui/models":
            return httpx.Response(200, text="<html>sample-key</html>")
        if path == "/locked/v1/models":
            return httpx.Response(401, text="sample-key")
        return httpx.Response(404, text="sample-key")

    real = httpx.Client
    transport = httpx.MockTransport(reply)
    monkeypatch.setattr(httpx, "Client", lambda **kwargs: real(transport=transport, **kwargs))
    url = "http://localhost:9000"
    assert custom_endpoints.discover(url, "sample-key", "codex_responses", {}) == (url + "/v1", ("one", "two"))
    assert seen == ["/models", "/v1/models", "/v1/responses"]
    for path, message in (("", "/chat/completions"), ("/locked", "rejected"), ("/ui", "non-JSON")):
        with pytest.raises(ValueError, match=message) as failed:
            custom_endpoints.discover(url + path, "sample-key", "chat_completions", {})
        assert "sample-key" not in str(failed.value)


def test_usage_counts_every_page_and_attributes_model_switch(tmp_path: Path) -> None:
    open_state(tmp_path).close()
    now = time.time()
    db = sqlite3.connect(tmp_path / "state.db")
    db.executemany("INSERT INTO sessions (id,source,model,started_at,input_tokens,output_tokens,api_call_count)"
                   " VALUES (?, 'cli', 'first', ?, 10, 5, 2)", [(str(i), now) for i in range(60)] + [("old", 1)])
    db.execute("INSERT INTO session_model_usage(session_id, model, billing_provider, billing_base_url, task,"
               "input_tokens,output_tokens,api_call_count) VALUES ('1','second','local','','',3,1,1)")
    calls = [{"function": {"name": "skill_view", "arguments": '{"name":"pdf"}'}}]
    db.execute("INSERT INTO messages(session_id,role,tool_calls,timestamp) VALUES('1','assistant',?,?)",
               (json.dumps(calls), now))
    db.commit()
    db.close()
    client = Client(tmp_path)
    try:
        assert client.fails("usage.summary", {"days": 0}) == "invalid_params"
        result = client.ok("usage.summary", {"days": 7})
        assert result["sessions"] == 60 and result["api_calls"] == 120
        assert result["input_tokens"] == 600 and result["output_tokens"] == 300
        assert result["models"] == [{"name": "first", "count": 896}, {"name": "second", "count": 4}]
        assert result["skills"] == [{"name": "pdf", "count": 1}]
        assert len(result["daily"]) == 1 and result["daily"][0]["input_tokens"] == 600
    finally:
        client.close()


def test_system_gui_activity_masks_private_fields_and_refuses_links(tmp_path: Path, backend: Client) -> None:
    logs = tmp_path / "logs"
    logs.mkdir(exist_ok=True)
    path = logs / "gui.log"
    path.write_text("first\nsecond\nAuthorization: Bearer not-a-real-key-value\n")
    result = backend.ok("logs.read", {"file": "gui", "lines": 2})["lines"]
    assert len(result) == 2 and result[0] == "second" and "not-a-real-key-value" not in result[1]
    path.unlink()
    path.symlink_to(tmp_path / ".env")
    assert backend.fails("logs.read", {"file": "gui"}) == "conflict"
    assert backend.fails("logs.read", {"file": "update"}) == "invalid_params"


def test_system_logs_report_non_regular_or_redirected_paths(tmp_path: Path, backend: Client) -> None:
    logs = tmp_path / "logs"
    logs.mkdir(exist_ok=True)
    (logs / "desktop.log").mkdir()
    assert backend.fails("logs.read", {"file": "desktop"}) == "conflict"
    logs.rename(tmp_path / "original-logs")
    logs.symlink_to(tmp_path / "original-logs", target_is_directory=True)
    assert backend.fails("logs.read", {"file": "agent"}) == "conflict"


def test_logs_read_filters_masks_and_blocks_escape(tmp_path: Path, backend: Client) -> None:
    logs = tmp_path / "logs"
    logs.mkdir(exist_ok=True)
    assert backend.ok("logs.read", {"file": "desktop"})["lines"] == []
    (logs / "desktop.log").write_text("2026-01-01 10:00:00 INFO hermes: benign\n"
                                       "2026-01-01 10:01:00 ERROR hermes: Error ABC\n"
                                       "trace: Authorization: Bearer not-a-real-key-value\n")
    result = backend.ok("logs.read", {"file": "desktop", "level": "warning"})["lines"]
    assert len(result) == 2 and "not-a-real-key-value" not in "".join(result)
    assert backend.ok("logs.read", {"file": "desktop", "search": "abc"})["lines"] == result[:1]
    assert backend.fails("logs.read", {"file": "../.env"}) == "invalid_params"
    assert backend.fails("gateway.restart") == "conflict"


def test_a_profile_handoff_blocks_restart_before_the_rpc_handler_spawns_a_process(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from tests.integration.test_profile_ownership import _mark

    from hermes.rpc.handlers import command_center
    from hermes.rpc.server import Fail

    app = assembly.start(Home.at(tmp_path))
    try:
        call = Call(Connection(send=lambda _: None), app.services)
        _mark(tmp_path, "default")
        monkeypatch.setattr(command_center.liveness, "gateway", lambda _: object())
        monkeypatch.setattr(command_center.subprocess, "Popen", lambda *_a, **_kw: pytest.fail("spawned a restart"))
        with pytest.raises(Fail, match="runs elsewhere"):
            command_center.restart(call, m.Empty())
        assert not (tmp_path / "logs/gateway.log").exists()
    finally:
        app.close()
