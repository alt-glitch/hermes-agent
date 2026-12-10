"""A metadata probe has a wall-clock bound, not just per-operation socket timeouts.

A new session resolves its context window through these probes, so a ``/models`` body that trickles
in one byte at a time, each well inside the read timeout, must not hold the caller. A real local server
trickles; the deadline is shortened so the test is quick.
"""

import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from providers.metadata import fetch_endpoint_model_metadata, transport


class _Trickle(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        try:
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", "1000000")
            self.end_headers()
            for _ in range(80):  # about 8 s at one byte per 0.1 s
                self.wfile.write(b" ")
                self.wfile.flush()
                if self.server.stop.wait(0.1):
                    return
        except (BrokenPipeError, ConnectionResetError):
            pass


@pytest.fixture
def trickling_endpoint(monkeypatch):
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Trickle)
    server.stop = threading.Event()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(transport, "TOTAL_DEADLINE_S", 0.5)
    yield f"http://127.0.0.1:{server.server_port}"
    server.stop.set()
    server.shutdown()
    server.server_close()


def test_a_trickling_models_body_returns_within_the_deadline(trickling_endpoint):
    started = time.monotonic()
    assert fetch_endpoint_model_metadata(trickling_endpoint + "/v1", force_refresh=True) == {}
    # Two candidates (/v1 and the bare root), each capped: far under the ~8 s the body takes.
    assert time.monotonic() - started < 3.0
