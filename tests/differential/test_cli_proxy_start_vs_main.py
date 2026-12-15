"""`hermes proxy start` run by both programs against one scripted upstream: what a client gets back and
what the upstream receives must be the same.

Each side serves on a port of its own with the same Nous login; `NOUS_INFERENCE_BASE_URL` (the
documented dev/staging override both programs honour) points the forwarding at `Upstream`, a local
server that records every request and answers from a script. The Portal (token refreshes) is
`test_model_auth_vs_main.StandIn` through its `sitecustomize.py` shim. One client session per side:

- a chat completion (the client's bearer and hop-by-hop headers dropped, the login's bearer sent,
  other headers and the body passed through), a listing with its query string;
- event streams: one that finished a choice but left out `data: [DONE]` (one frame appended:
  `main` ce7f805869), one that sent it (not doubled), one that ended in an error event, one with an
  unreadable last event (nothing appended: 93591eccb5);
- a path the upstream does not serve (404 naming the allowed ones), `/health`;
- requests a web page could make (a rebound `Host`, a foreign `Origin`, `Sec-Fetch-Site: cross-site`)
  refused with 403 and never forwarded (4b1ff38e51, c30ec25ec7), and a body over 10 MB (413);
- an upstream 401: the login is refreshed once and the request sent again with the new bearer.

Then SIGINT: the process ends 0, its stderr (the banner, port masked) equal, and the stores equal.
"""

import http.client
import importlib.util
import json
import signal
import socket
import subprocess
import time
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from typing import Any

import pytest
import test_model_auth_vs_main as base
from main_tree import requires_main
from test_cli_proxy_vs_main import IGNORED, live_login, store
from test_model_auth_logins_vs_main import GRANTED, NOUS_TOKEN, clean, differences, nous_stand_in, ok, xai_stand_in
from test_model_auth_vs_main import jwt, prepare

pytestmark = requires_main
_spec = importlib.util.spec_from_file_location("waiting", Path(__file__).resolve().parents[1] / "integration" /
                                               "waiting.py")
assert _spec is not None and _spec.loader is not None
waiting = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(waiting)

SECOND = jwt({"exp": int(time.time() + 7200), "iat": int(time.time()), "scope": "inference:invoke cloud_agents:manage",
              "jti": "second"})
RENEWED = ok({"access_token": SECOND, "refresh_token": "nous-rt-2", "expires_in": 7200, "token_type": "Bearer",
              "scope": "inference:invoke cloud_agents:manage"})
FINISHED = (b'data: {"choices":[{"delta":{"content":"hi"},"finish_reason":null}]}\n\n'
            b'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\n')
STREAMS = {
    "no-done": FINISHED,
    "done": FINISHED + b"data: [DONE]\n\n",
    "error": (b'data: {"choices":[{"delta":{"content":"x"},"finish_reason":null}]}\n\n'
              b'data: {"error":{"message":"boom"}}\n\n'),
    "broken-tail": FINISHED + b"data: {not json\n\n",
    "split-event": b'data: {"choices":[{"delta":{},\ndata: "finish_reason":"stop"}]}\n\n',
}


class Upstream:
    """The provider: records each request and answers by path (a stream by the `stream` field)."""

    def __init__(self) -> None:
        self.seen: list[tuple[str, str, dict[str, str], bytes]] = []
        self.refuse_once: set[str] = set()     # tokens refused the first time they are seen
        self.refusal = 401
        upstream = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"      # the body ends when the connection does

            def answer(self) -> None:
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                headers = {k.lower(): v for k, v in self.headers.items() if k.lower() not in ("host", "content-length")}
                upstream.seen.append((self.command, self.path, headers, body))
                token = headers.get("authorization", "")
                if token in upstream.refuse_once:
                    upstream.refuse_once.discard(token)
                    self._send(upstream.refusal, "application/json", b'{"error":{"message":"refused"}}')
                    return
                kind = json.loads(body).get("stream") if body.startswith(b"{") else None
                if kind in STREAMS:
                    self._send(200, "text/event-stream", STREAMS[kind])
                else:
                    self._send(200, "application/json", json.dumps({"path": self.path, "ok": True}).encode())

            def _send(self, status: int, kind: str, data: bytes) -> None:
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("X-Upstream", "scripted")
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = answer

            def log_message(self, format: str, *args: object) -> None:
                pass

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.http.server_address[1]}/v1"

    @contextmanager
    def running(self) -> Iterator[Upstream]:
        thread = Thread(target=self.http.serve_forever, daemon=True)
        thread.start()
        try:
            yield self
        finally:
            self.http.shutdown()
            self.http.server_close()
            thread.join()


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _call(port: int, method: str, path: str, body: bytes | None = None, headers: dict[str, str] | None = None
          ) -> tuple[int, str, bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        response = conn.getresponse()
        return response.status, response.getheader("Content-Type") or "", response.read()
    finally:
        conn.close()


def _answers(port: int) -> bool:
    try:
        return _call(port, "GET", "/health")[0] == 200
    except OSError:
        return False


def _session(port: int, upstream: Upstream) -> list[Any]:
    """One client's requests; what it got back, and what the upstream received for each."""
    got: list[Any] = []

    def chat(payload: dict[str, Any], **headers: str) -> None:
        start = len(upstream.seen)
        sent = {"Authorization": "Bearer anything", "Content-Type": "application/json", **headers}
        reply = _call(port, "POST", "/v1/chat/completions", json.dumps(payload).encode(), sent)
        got.append((payload, headers, reply, upstream.seen[start:]))

    chat({"model": "m", "messages": [{"role": "user", "content": "hi"}]}, **{"X-Client": "kept",
         "Proxy-Authorization": "Basic x", "Keep-Alive": "timeout=5"})
    start = len(upstream.seen)
    got.append(("models", _call(port, "GET", "/v1/models?limit=2&x=a%20b"), upstream.seen[start:]))
    for kind in STREAMS:
        chat({"model": "m", "stream": kind})
    for path in ("/v1/responses", "/v1/../etc", "/health", "/elsewhere"):
        start = len(upstream.seen)
        got.append((path, _call(port, "GET", path), upstream.seen[start:]))
    for headers in ({"Host": "rebound.example:1"}, {"Origin": "http://evil.example"},
                    {"Origin": f"http://127.0.0.1:{port}"}, {"Sec-Fetch-Site": "cross-site"},
                    {"Sec-Fetch-Site": "none"}, {"Host": f"localhost.:{port}"}):
        start = len(upstream.seen)
        got.append((sorted(headers), _call(port, "POST", "/v1/chat/completions", b"{}",
                                           {"Content-Type": "application/json", **headers}), upstream.seen[start:]))
    start = len(upstream.seen)
    status, _kind, _body = _call(port, "POST", "/v1/embeddings", b"x" * 10_000_001, {"Content-Type": "text/plain"})
    got.append(("huge", status, upstream.seen[start:]))
    upstream.refuse_once.add(f"Bearer {NOUS_TOKEN}")
    chat({"model": "m", "messages": []})
    return got


def _masked(value: Any, port: int) -> Any:
    return json.loads(json.dumps(value, default=lambda b: b.decode("utf-8", "replace")).replace(str(port), "<port>"))


def test_proxy_start_forwards_as_main(tmp_path: Path) -> None:
    prepare(tmp_path, store(nous=live_login()))
    upstream, portal = Upstream(), nous_stand_in([GRANTED, RENEWED])
    results: dict[str, Any] = {}
    with upstream.running(), portal.running() as server:
        environ = {**base.network(tmp_path, server), "NOUS_INFERENCE_BASE_URL": upstream.url}
        for side in ("main", "new"):
            upstream.seen.clear()
            server.seen.clear()
            for route in server.routes.values():
                getattr(route, "reset", lambda: None)()
            port = _free_port()
            command, env, cwd = base.launch(side, tmp_path, ["proxy", "start", "--port", str(port)], environ)
            proc = subprocess.Popen(command, env=env, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    text=True)
            try:
                waiting.until(lambda p=port, pr=proc: _answers(p) or pr.poll() is not None, timeout=60,
                              why=f"{side}: the proxy never answered")
                assert proc.poll() is None, proc.communicate()
                session = _session(port, upstream)
                proc.send_signal(signal.SIGINT)
                out, err = proc.communicate(timeout=60)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.communicate()
            auth = json.loads((tmp_path / side / "home" / "auth.json").read_text())
            results[side] = (_masked(session, port), out, err.replace(str(port), "<port>"), proc.returncode,
                             clean(auth, IGNORED), [s[:3] for s in server.seen])
    for index, name in enumerate(("session", "stdout", "stderr", "exit code", "auth.json", "portal requests")):
        assert results["new"][index] == results["main"][index], (
            name + "\n" + "\n".join(differences(results["main"][index], results["new"][index])))
    session = results["new"][0]
    assert session[0][3][0][2]["authorization"] == f"Bearer {NOUS_TOKEN}"   # never the client's own bearer
    refused_then = [seen[2]["authorization"] for seen in session[-1][3]]
    assert refused_then == [f"Bearer {NOUS_TOKEN}", f"Bearer {SECOND}"], "resent once, with the renewed token"
    assert results["new"][3] == 0
    streamed = {payload["stream"]: reply[2].count("data: [DONE]") for payload, _h, reply, _seen in session[2:7]}
    assert streamed == {"no-done": 1, "done": 1, "error": 0, "broken-tail": 0, "split-event": 1}
    assert session[2][2][2].endswith("data: [DONE]\n\n")
    refused = session[11:17]
    assert [(r[1][0], bool(r[2])) for r in refused] == [(403, False), (403, False), (200, True), (403, False),
                                                         (200, True), (200, True)]
    assert session[17][1:] == [413, []]


def test_proxy_start_port_in_use(tmp_path: Path) -> None:
    """A port already taken: the bind failure is reported and the exit code is 1."""
    prepare(tmp_path, store(nous=live_login()))
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        port = taken.getsockname()[1]
        portal = nous_stand_in([GRANTED])
        ran = {}
        with portal.running() as server:
            environ = base.network(tmp_path, server)
            for side in ("main", "new"):
                command, env, cwd = base.launch(side, tmp_path, ["proxy", "start", "--port", str(port)], environ)
                done = subprocess.run(command, env=env, cwd=cwd, capture_output=True, text=True, timeout=120,
                                      check=False)
                ran[side] = (done.stdout, done.stderr.replace(str(port), "<port>"), done.returncode)
    assert ran["new"] == ran["main"]
    assert ran["new"][2] == 1


REFRESHED = jwt({"exp": int(time.time() + 21600), "sub": "renewed"})


@pytest.mark.parametrize("status, refreshable", [(401, False), (429, False), (401, True), (429, True)])
def test_proxy_start_xai_moves_to_the_next_key(tmp_path: Path, status: int, refreshable: bool) -> None:
    """Two xAI OAuth rows. A 401 on a row that has a refresh token: the row is refreshed (one POST to
    auth.x.ai) and the request sent again with its new token. Otherwise (a 429, or no refresh token)
    the first row is benched and the request goes out once more with the second (`main`'s pool
    rotation). A client sees the second answer."""
    def row(name: str, priority: int) -> dict[str, Any]:
        found = {"id": f"aaa00{priority + 1}", "label": name, "auth_type": "oauth", "priority": priority,
                 "source": f"manual:{name}", "access_token": jwt({"exp": int(time.time() + 21600), "sub": name}),
                 "base_url": "<upstream>"}
        return {**found, "refresh_token": f"rt-{name}"} if refreshable else found
    upstream = Upstream()
    upstream.refusal = status
    rows = [row("first", 0), row("second", 1)]
    for r in rows:
        r["base_url"] = upstream.url
    prepare(tmp_path, {"home/auth.json": {"version": 1, "providers": {}, "credential_pool": {"xai-oauth": rows}}})
    results: dict[str, Any] = {}
    issuer = xai_stand_in(ok({"access_token": REFRESHED, "refresh_token": "rt-renewed", "expires_in": 21600,
                              "token_type": "Bearer"}))
    with upstream.running(), issuer.running() as server:
        environ = base.network(tmp_path, server)
        for side in ("main", "new"):
            upstream.seen.clear()
            server.seen.clear()
            upstream.refuse_once = {f"Bearer {rows[0]['access_token']}"}
            port = _free_port()
            command, env, cwd = base.launch(side, tmp_path, ["proxy", "start", "--provider", "xai", "--port",
                                                             str(port)], environ)
            proc = subprocess.Popen(command, env=env, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    text=True)
            try:
                waiting.until(lambda p=port, pr=proc: _answers(p) or pr.poll() is not None, timeout=60,
                              why=f"{side}: the proxy never answered")
                reply = _call(port, "POST", "/v1/responses", b'{"model":"grok"}', {"Content-Type": "application/json"})
                proc.send_signal(signal.SIGINT)
                out, _err = proc.communicate(timeout=60)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.communicate()
            auth = json.loads((tmp_path / side / "home" / "auth.json").read_text())
            results[side] = (_masked([reply, upstream.seen], port), out, proc.returncode, clean(auth, IGNORED),
                             [s[:3] for s in server.seen])
    for index, name in enumerate(("session", "stdout", "exit code", "auth.json", "requests elsewhere")):
        assert results["new"][index] == results["main"][index], (
            name + "\n" + "\n".join(differences(results["main"][index], results["new"][index])))
    bearers = [seen[2]["authorization"] for seen in results["new"][0][1]]
    second = REFRESHED if status == 401 and refreshable else rows[1]["access_token"]
    assert bearers == [f"Bearer {rows[0]['access_token']}", f"Bearer {second}"]
    assert results["new"][0][0][0] == 200


def test_proxy_start_on_a_wildcard_bind_refuses_every_page(tmp_path: Path) -> None:
    """`--host 0.0.0.0` is the user's LAN opt-in: any Host name may reach it, but a request a web page made (an
    Origin, even its own; Sec-Fetch-Site other than none) is refused (`main` b7ea7a7759)."""
    prepare(tmp_path, store(nous=live_login()))
    upstream, portal = Upstream(), nous_stand_in([GRANTED])
    results: dict[str, Any] = {}
    with upstream.running(), portal.running() as server:
        environ = {**base.network(tmp_path, server), "NOUS_INFERENCE_BASE_URL": upstream.url}
        for side in ("main", "new"):
            upstream.seen.clear()
            port = _free_port()
            command, env, cwd = base.launch(side, tmp_path, ["proxy", "start", "--host", "0.0.0.0", "--port",
                                                             str(port)], environ)
            proc = subprocess.Popen(command, env=env, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    text=True)
            try:
                waiting.until(lambda p=port, pr=proc: _answers(p) or pr.poll() is not None, timeout=60,
                              why=f"{side}: the proxy never answered")
                got = [(sorted(h), _call(port, "POST", "/v1/chat/completions", b"{}",
                                         {"Content-Type": "application/json", **h})[0])
                       for h in ({"Host": "anything.lan:1"}, {"Origin": f"http://127.0.0.1:{port}"},
                                 {"Sec-Fetch-Site": "same-origin"}, {"Sec-Fetch-Site": "none"})]
                proc.send_signal(signal.SIGINT)
                proc.communicate(timeout=60)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.communicate()
            results[side] = (got, proc.returncode)
    assert results["new"] == results["main"]
    assert [status for _h, status in results["new"][0]] == [200, 403, 403, 200]
