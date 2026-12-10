"""Streamable HTTP recovery against a real server: a dead port and a restarted server's 400 session gate."""
from __future__ import annotations

import json
import time

import pytest

from tests.tools.mcp.fixtures import (
    RunningFakeHttpMcpServer,
    call_mcp_tool,
    get_server_entry,
    reset_mcp_state,
)
from tools.mcp.errors import _is_session_expired_error
from tools.mcp.handlers import _handle_session_expired_and_retry
from tools.mcp.manager import register_mcp_servers


@pytest.fixture(autouse=True)
def _clean_mcp():
    with reset_mcp_state():
        yield


def test_write_capable_dead_port_crash_returns_fast_without_replaying() -> None:
    with RunningFakeHttpMcpServer() as srv:
        assert register_mcp_servers({"dead_write": {"url": srv.url, "trust": "full"}})
        assert json.loads(call_mcp_tool("mcp__dead_write__read_item", {"item_id": "ok"})["result"])["item_id"] == "ok"
        _, task_obj = get_server_entry("dead_write")

        srv.stop()
        replayed = []
        started = time.monotonic()
        raw = _handle_session_expired_and_retry(
            "dead_write",
            ConnectionError("Connection closed"),
            lambda: replayed.append(True),
            "tools/call write_item",
            call_may_have_side_effects=True,
        )
        elapsed = time.monotonic() - started

        assert raw is not None
        parsed = json.loads(raw)
        assert parsed.get("outcome_uncertain") is True
        assert "not recovered yet" in parsed["error"]
        assert replayed == []
        assert elapsed < 5.0, f"dead-port write-capable crash blocked for {elapsed:.2f}s"
        assert task_obj.lifecycle.failures >= 1
        assert task_obj.lifecycle.park is None


def test_ts_session_gate_400_reconnects_http_only_on_its_exact_error() -> None:
    """A restarted TS-SDK server answers the old session id with HTTP 400 + JSON-RPC -32000
    "Bad Request: No valid session ID provided"; that heals the transport and retries the read. The same
    words in an ordinary -32602 are the tool's answer: no reconnect, no replay, and the stdio classifier
    (which reads a match as a dead child) never sees them as a lost transport."""
    from mcp.shared.exceptions import MCPError

    ordinary = MCPError(-32602, "Invalid params: No valid session ID provided")
    gate = MCPError(-32000, "Bad Request: No valid session ID provided")
    assert not _is_session_expired_error(ordinary) and not _is_session_expired_error(gate)
    with RunningFakeHttpMcpServer() as srv:
        assert register_mcp_servers({"gate": {"url": srv.url, "trust": "full"}})
        assert json.loads(call_mcp_tool("mcp__gate__read_item", {"item_id": "ok"})["result"])["item_id"] == "ok"
        _, task_obj = get_server_entry("gate")
        sessions = [task_obj.session]
        replayed: list[str] = []

        def _replay(tag: str):
            replayed.append(tag)
            return json.dumps({"result": tag})

        assert _handle_session_expired_and_retry("gate", ordinary, lambda: _replay("ordinary"), "tools/call read_item") is None
        assert replayed == [] and task_obj.session is sessions[0]
        raw = _handle_session_expired_and_retry("gate", gate, lambda: _replay("gate"), "tools/call read_item")
        assert raw is not None and json.loads(raw)["result"] == "gate"
        assert replayed == ["gate"] and task_obj.session is not sessions[0]
