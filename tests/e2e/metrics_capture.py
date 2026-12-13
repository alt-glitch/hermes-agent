"""A stand-in for the Nous telemetry ingest service: a real HTTP server on loopback that keeps every
package POSTed to it (gzip bodies inflated) and answers with a scripted status (202 by default).

    capture = serve()                   # capture.url is the endpoint to write into a profile's config
    capture.statuses.extend([503, 429]) # the next answers, then 202 again
    capture.hold = threading.Event()    # answers wait until the test sets it
    capture.packages                    # the JSON packages received, in order
"""

import gzip
import json
import threading
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


@dataclass
class Capture:
    server: ThreadingHTTPServer
    packages: list[dict] = field(default_factory=list)
    headers: list[dict[str, str]] = field(default_factory=list)
    statuses: list[int] = field(default_factory=list)
    received: threading.Condition = field(default_factory=threading.Condition)
    # When set, each answer waits for this event after the package is kept (a test acts mid-request).
    hold: threading.Event | None = None

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}/v1/telemetry"

    def wait_for(self, count: int, timeout: float = 10.0) -> bool:
        with self.received:
            return self.received.wait_for(lambda: len(self.packages) >= count, timeout)

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def serve() -> Capture:
    capture: Capture

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            if self.headers.get("Content-Encoding") == "gzip":
                body = gzip.decompress(body)
            status = capture.statuses.pop(0) if capture.statuses else 202
            with capture.received:
                capture.headers.append({k.lower(): v for k, v in self.headers.items()})
                capture.packages.append(json.loads(body))
                capture.received.notify_all()
            if capture.hold is not None:
                capture.hold.wait(30)
            self.send_response(status)
            if status == 429:
                self.send_header("Retry-After", "60")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *_args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    capture = Capture(server)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return capture
