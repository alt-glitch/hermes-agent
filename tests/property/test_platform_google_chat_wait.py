"""GD-12 (rate-limit wait parsing) for Google Chat (`GoogleChatAdapter.send` against a local server).

Invariant: whatever a 429 or a 5xx from the Chat API carries in `Retry-After` (seconds, junk, `inf`,
`1e400`, a 5,000-digit integer, nothing), the refused send carries a wait that is finite and in
[0, 3600] seconds, never an exception of its own; Chat usually names no wait, and then the send waits
one second, as `main`'s own retry did first. Other refusals carry no wait; a 404 (the space is gone)
marks the chat gone. `main` retried inside the adapter and read no
header at all (`adapter.py:1284-1302`), so the `@example`s replay the values that broke other
platforms' parsers (`bugclasses/gateway-delivery.md` GD-12).
"""
from __future__ import annotations

import asyncio
import json
import math
import tempfile
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes.gateway.platforms.http_client import Web
from hermes.gateway.platforms.google_chat import GoogleChatAdapter
from hermes.gateway.platforms.google_chat.auth import Metadata, Tokens, UserTokens
from hermes.gateway.platforms.google_chat.id_token import Certificates, Verifier
from hermes.gateway.platforms.google_chat.inbound import ThreadCounts
from hermes.gateway.types import ChatRef, ChatType, Outbound, Outcome, ReplyTarget

ANSWER: dict[str, Any] = {"status": 429, "header": ""}


class _Chat(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        return

    def do_GET(self) -> None:   # the metadata server's token
        self.reply(200, {"access_token": "t", "expires_in": 3600}, "")

    def do_POST(self) -> None:
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.reply(ANSWER["status"], {"error": {"code": ANSWER["status"], "message": "no", "status": "X"}},
                   ANSWER["header"])

    def reply(self, status: int, body: dict[str, Any], header: str) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        if header:
            self.send_header("Retry-After", header)
        self.end_headers()
        self.wfile.write(data)


@pytest.fixture(scope="module")
def adapter() -> Iterator[GoogleChatAdapter]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Chat)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}"
    home = Path(tempfile.mkdtemp(prefix="gchat-wait-"))
    web = Web(timeout=5.0)
    yield GoogleChatAdapter(web, Tokens(web, Metadata(url.removeprefix("http://"))), UserTokens(web, home),
                            ThreadCounts(home / "counts.json"), home=home, subscription="projects/p/subscriptions/s",
                            chat_url=url, pubsub_url=url, max_messages=1, thinking="…",
                            verifier=Verifier(Certificates(web), audience="", emails=""))
    server.shutdown()
    server.server_close()


HEADERS = st.one_of(st.just(""), st.text(alphabet="0123456789.-+eE inf", max_size=12),
                    st.integers(0, 10**6).map(str), st.floats(allow_nan=True, allow_infinity=True).map(repr))


@settings(max_examples=150, deadline=None)
@example(429, "inf")
@example(429, "1e400")
@example(503, "9" * 5000)
@example(429, "")
@example(403, "5")
@given(st.sampled_from([400, 403, 404, 429, 500, 502, 503, 504]), HEADERS)
def test_a_refused_send_carries_a_bounded_wait(adapter: GoogleChatAdapter, status: int, header: str) -> None:
    ANSWER.update(status=status, header=header)
    chat = ChatRef("google_chat", "spaces/A", ChatType.GROUP, thread_id="spaces/A/threads/T")
    result = asyncio.run(adapter.send(Outbound(ReplyTarget(chat), "hello")))
    assert result.outcome is Outcome.REFUSED
    if status in (429, 500, 502, 503, 504):
        assert result.retry_after is not None and not result.gone
        assert math.isfinite(result.retry_after.seconds) and 0 <= result.retry_after.seconds <= 3600
    else:
        assert result.retry_after is None and result.gone == (status == 404)
