"""GD-12 (a server's wait hint is finite and bounded) over Signal's send answers, through the adapter's
real `send` against a scripted signal-cli JSON-RPC endpoint.

signal-cli reports Signal's rate limit three ways: the typed code -5 with each recipient's
`retryAfterSeconds` under `error.data.response.results` (signal-cli 0.14.3 on), a `RATE_LIMIT_FAILURE`
result inside a successful answer, and older or attachment-path errors whose message only says
"Retry after N seconds" (libsignal's `RetryLaterException` wrapped in `AttachmentInvalidException`).
Invariant: whatever value or text the hint holds, `send` returns without raising, a rate limit always
carries a wait (signal-cli does not always name one), and the wait is finite and within [0, 3600];
an unregistered recipient is gone and carries no wait.

`main`'s parser (`agent/retry_utils.parse_retry_after_seconds` via `signal_rate_limit.py`) returned
`inf` for `"inf"`/`"1e400"` and raised `OverflowError` for `10**400` (the class's confirmed
counterexample); the `@example`s feed those. Broken variant evidence:
`_refs/tmp/platforms/broken/signal-GD-12.txt` (the hint read with `float()`).
"""
from __future__ import annotations

import asyncio
import json
import math
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from hermes.gateway import ChatRef, ChatType, Outbound, Outcome, ReplyTarget
from hermes.gateway.platforms.http_client import Web
from hermes.gateway.platforms.signal import SignalAdapter
from hermes.gateway.platforms.signal.inbound import Policy

HINTS = st.one_of(st.integers(-10, 10**6), st.integers(min_value=10**300, max_value=10**400), st.floats(),
                  st.text(max_size=12), st.sampled_from(["inf", "1e400", "-5", "NaN", "4", "4.5", ""]), st.none())


class Endpoint:
    def __init__(self) -> None:
        self.answer: dict[str, Any] = {}
        endpoint = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: object) -> None:
                pass

            def do_POST(self) -> None:
                self.rfile.read(int(self.headers.get("Content-Length", 0)))
                data = json.dumps(endpoint.answer).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture(scope="module")
def endpoint() -> Iterator[Endpoint]:
    found = Endpoint()
    yield found
    found.server.shutdown()


def _send(endpoint: Endpoint, answer: dict[str, Any]) -> Any:
    endpoint.answer = answer
    adapter = SignalAdapter(Web(f"http://127.0.0.1:{endpoint.server.server_address[1]}"),
                            Policy("+15559990000", frozenset(), False), reactions=True)
    chat = ChatRef("signal", "group:abc==", ChatType.GROUP)
    return asyncio.run(adapter.send(Outbound(ReplyTarget(chat), text="hello")))


@settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(HINTS, st.sampled_from(["typed", "result", "message"]))
@example("inf", "typed")
@example("1e400", "typed")
@example(10**400, "result")
@example("99999999999999999999", "message")
def test_a_rate_limit_always_carries_a_bounded_wait(endpoint: Endpoint, hint: Any, shape: str) -> None:
    if shape == "typed":
        answer = {"error": {"code": -5, "message": "Failed to send message due to rate limiting",
                            "data": {"response": {"results": [{"type": "RATE_LIMIT_FAILURE",
                                                               "retryAfterSeconds": hint}]}}}}
    elif shape == "result":
        answer = {"result": {"timestamp": 1, "results": [{"type": "RATE_LIMIT_FAILURE", "retryAfterSeconds": hint}]}}
    else:
        answer = {"error": {"code": -32603, "message": f"Failed: RetryLaterException: Retry after {hint} seconds"}}
    result = _send(endpoint, json.loads(json.dumps(answer, default=str)))
    assert result.outcome is Outcome.REFUSED and not result.gone
    assert result.retry_after is not None
    assert math.isfinite(result.retry_after.seconds) and 0 <= result.retry_after.seconds <= 3600


def test_an_unregistered_recipient_is_gone(endpoint: Endpoint) -> None:
    result = _send(endpoint, {"error": {"code": -1, "message": "Failed to send message", "data": {"response": {
        "results": [{"type": "UNREGISTERED_FAILURE"}]}}}})
    assert result.outcome is Outcome.REFUSED and result.gone and result.retry_after is None
    result = _send(endpoint, {"result": {"timestamp": 2, "results": [{"type": "UNREGISTERED_FAILURE"}]}})
    assert result.gone
    assert _send(endpoint, {"result": {"timestamp": 3, "results": [{"type": "SUCCESS"}]}}).message_id == "3"
