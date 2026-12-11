"""GD-12 (rate-limit wait parsing) for Matrix (`platforms/matrix/api.Refusal`, `MatrixAdapter.send`).

Invariant: whatever a homeserver puts in `M_LIMIT_EXCEEDED`'s `retry_after_ms` (a number, a string,
a float, a huge integer, junk) or in a 429's `Retry-After`, the refused send carries a wait that is
finite, in [0, 3600] seconds, read as milliseconds, never an exception of its own; and a refusal
that is not a rate limit carries none. `main` passed mautrix's exception text up and kept no wait
at all (`adapter.py:1242-1252`), so there is no Matrix counterexample of its own to replay; the
`@example`s feed the values that broke other platforms' parsers (`bugclasses/gateway-delivery.md`
GD-12: `inf`, `1e400`, a 5,000-digit integer).
"""

import asyncio
import json
import math
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes.core.secret import Secret
from hermes.gateway.platforms.matrix import MatrixAdapter
from hermes.gateway.platforms.matrix.api import Api
from hermes.gateway.platforms.matrix.inbound import Reader
from hermes.gateway.platforms.matrix.options import Options
from hermes.gateway.platforms.matrix.rooms import Rooms, Threads
from hermes.gateway.types import ChatRef, ChatType, Outbound, ReplyTarget

ANSWER: dict[str, Any] = {"status": 429, "body": b"", "header": ""}


class _Limited(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        return

    def do_PUT(self) -> None:
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.send_response(ANSWER["status"])
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(ANSWER["body"])))
        if ANSWER["header"]:
            self.send_header("Retry-After", ANSWER["header"])
        self.end_headers()
        self.wfile.write(ANSWER["body"])


LOOP = asyncio.new_event_loop()   # the adapter's aiohttp session lives in one loop, as in the gateway


@pytest.fixture(scope="module")
def server(tmp_path_factory: pytest.TempPathFactory) -> Iterator[MatrixAdapter]:
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Limited)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    api = Api(f"http://127.0.0.1:{httpd.server_address[1]}")
    api.auth(Secret("syt_x"))
    reader = Reader(Options(), Rooms(), Threads(tmp_path_factory.mktemp("m") / "matrix_threads.json"), me="@h:l")
    adapter = MatrixAdapter(Options(), api, reader, store=tmp_path_factory.mktemp("store"), invites=lambda user: False)
    yield adapter
    LOOP.run_until_complete(adapter.close())
    httpd.shutdown()
    httpd.server_close()


VALUES = st.one_of(st.integers(-(10**6), 10**30), st.floats(allow_nan=True, allow_infinity=True),
                   st.text(max_size=20), st.booleans(), st.none(), st.just([1]))


def _body(value: Any) -> bytes:
    if isinstance(value, tuple):   # a literal the JSON encoder will not write (5,000 digits)
        return b'{"errcode": "M_LIMIT_EXCEEDED", "error": "Too Many Requests", "retry_after_ms": ' + \
            value[1].encode() + b"}"
    if isinstance(value, float) and not math.isfinite(value):
        return b'{"errcode": "M_LIMIT_EXCEEDED", "error": "Too Many Requests", "retry_after_ms": ' + \
            repr(value).replace("inf", "Infinity").replace("nan", "NaN").encode() + b"}"
    return json.dumps({"errcode": "M_LIMIT_EXCEEDED", "error": "Too Many Requests", "retry_after_ms": value}).encode()


@settings(max_examples=150, deadline=None)
@given(value=VALUES, header=st.sampled_from(["", "3", "Infinity", "-1", "9" * 400]), status=st.sampled_from([429, 400]))
@example(value=float("inf"), header="", status=429)
@example(value="1e400", header="", status=429)
@example(value=("raw", "9" * 5000), header="", status=429)
@example(value=1500, header="", status=429)
def test_a_rate_limit_always_waits_a_finite_bounded_time(server: MatrixAdapter, value: Any, header: str,
                                                        status: int) -> None:
    ANSWER.update(status=status, body=_body(value), header=header)
    chat = ChatRef("matrix", "!r:l", ChatType.DM)
    sent = LOOP.run_until_complete(server.send(Outbound(ReplyTarget(chat), "hello")))
    assert sent.outcome.value == "refused" and not sent.gone
    wait = sent.retry_after
    assert wait is not None   # M_LIMIT_EXCEEDED is a rate limit, whatever the status says
    assert math.isfinite(wait.seconds) and 0 <= wait.seconds <= 3600
    if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 3_600_000:
        assert wait.seconds == pytest.approx(value / 1000)


@settings(max_examples=40, deadline=None)
@given(errcode=st.sampled_from(["M_FORBIDDEN", "M_NOT_FOUND", "M_UNKNOWN", "M_TOO_LARGE"]),
       status=st.sampled_from([400, 403, 404, 413, 500]))
def test_other_refusals_carry_no_wait(server: MatrixAdapter, errcode: str, status: int) -> None:
    ANSWER.update(status=status, body=json.dumps({"errcode": errcode, "error": "no"}).encode(), header="7")
    sent = LOOP.run_until_complete(server.send(Outbound(ReplyTarget(ChatRef("matrix", "!r:l", ChatType.DM)), "hello")))
    assert sent.outcome.value == "refused" and sent.retry_after is None
    assert sent.gone == (errcode in ("M_FORBIDDEN", "M_NOT_FOUND") or status in (403, 404))
