"""GD-12 (rate-limit / Retry-After parsing) for Slack's Web API client (`platforms/slack/_api.Api`)
and the adapter's send (`SlackAdapter.send`).

Invariant: whatever `Retry-After` header Slack sends with a 429 (`ratelimited`), the call fails
with a wait that is finite and within [0, 3600] seconds (1 s when the header says nothing usable),
never an exception of its own and never an infinite or negative sleep; the refused send carries
that wait to the gateway.

Baseline counterexample (`notes/bugclasses/gateway-delivery.md` GD-12): `main`'s
`parse_retry_after_seconds` returns `inf` for `"Infinity"` and `"1e400"`, and raises
`OverflowError` for a 5,000-digit integer; `main`'s Slack send passes that through
(`_retry_after_from_exc`). The `@example`s feed those headers.
"""
from __future__ import annotations

import asyncio
import math
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes.core.secret import Secret
from hermes.gateway.platforms.slack import SlackAdapter
from hermes.gateway.platforms.slack._api import Api, SlackError
from hermes.gateway.platforms.slack._inbound import Reader, Workspace
from hermes.gateway.platforms.slack._options import Options
from hermes.gateway.types import ChatRef, ChatType, Outbound, ReplyTarget

HEADER: dict[str, str] = {"value": ""}


class _Limited(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        return

    def do_POST(self) -> None:
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        body = b'{"ok": false, "error": "ratelimited"}'
        self.send_response(429)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        if HEADER["value"]:
            self.send_header("Retry-After", HEADER["value"])
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture(scope="module")
def server() -> Any:
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Limited)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}/api"
    httpd.shutdown()
    httpd.server_close()


HEADERS = st.one_of(st.text(st.characters(min_codepoint=0x21, max_codepoint=0x7E), max_size=40),
                    st.integers(-(10**6), 10**30).map(str), st.floats(allow_nan=True).map(repr), st.just(""))


@settings(max_examples=200, deadline=None)
@given(header=HEADERS)
@example(header="Infinity")
@example(header="1e400")
@example(header="9" * 5000)
@example(header="-5")
@example(header="Wed, 21 Oct 2015 07:28:00 GMT")
def test_a_rate_limit_always_waits_a_finite_bounded_time(server: str, header: str) -> None:
    HEADER["value"] = header
    api = Api(server)
    with pytest.raises(SlackError) as refused:
        asyncio.run(api.call("chat.postMessage", Secret("xoxb-x"), {"channel": "C1", "text": "hi"}))
    wait = refused.value.retry_after
    assert refused.value.code == "ratelimited" and wait is not None
    assert math.isfinite(wait.seconds) and 0 <= wait.seconds <= 3600

    adapter = SlackAdapter(api, [Secret("xoxb-x")], Secret("xapp-x"), Options())
    adapter.reader = Reader(api, Options(), {"T1": Workspace("T1", Secret("xoxb-x"), "UBOT")}, adapter.memory)
    sent = asyncio.run(adapter.send(Outbound(ReplyTarget(ChatRef("slack", "C1", ChatType.GROUP, "1.1", "T1")),
                                             "hello")))
    assert sent.outcome.value == "refused" and sent.retry_after == wait and not sent.gone
