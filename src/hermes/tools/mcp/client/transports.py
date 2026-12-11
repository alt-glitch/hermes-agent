"""The three MCP transports, on the standard library: a child's stdio, Streamable HTTP, and the
legacy HTTP+SSE pair.

- `Stdio`: the child starts through the tools' spawn primitive (its own session, a tagged process
  tree), so `close()` ends every process it started (TS13). One reader thread splits stdout into
  messages and appends stderr to `logs/mcp-stderr.log`; the leader's exit closes the transport.
- `StreamableHttp`: every message is a POST; a request's answer comes back as JSON or as an
  event stream read on its own thread (it may carry progress and server requests first). The
  `Mcp-Session-Id` the server assigns rides on every later message.
- `LegacySse`: a GET event stream whose first `endpoint` event names where to POST.
"""
from __future__ import annotations

import contextlib
import errno
import http.client
import json
import logging
import selectors
import ssl
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit

from hermes.tools.exec.spawn import Child, Stdin, read_some, spawn
from hermes.tools.mcp.client.jsonrpc import Closed, Deliver, Fail, HttpRefused, parse_lines

logger = logging.getLogger(__name__)

PROTOCOL = "2025-11-25"
_LINGER_S = 0.2
_STDERR_CAP = 2 * 1024 * 1024


class Stdio:
    def __init__(self, argv: Sequence[str], *, cwd: str, env: Mapping[str, str], stderr_log: Path | None,
                 label: str) -> None:
        self._argv, self._cwd, self._env = list(argv), cwd, dict(env)
        self._log, self._label = stderr_log, label
        self._write = threading.Lock()
        self.child: Child | None = None
        self.tail = ""

    def start(self, deliver: Deliver, fail: Fail) -> None:
        self.child = spawn(self._argv, cwd=self._cwd, env=self._env, stdin=Stdin.PIPE, merge=False)
        threading.Thread(target=self._read, args=(self.child, deliver, fail), daemon=True,
                         name=f"mcp-stdio-{self._label}").start()

    def alive(self) -> bool:
        return self.child is not None and self.child.poll() is None

    def send(self, message: Mapping[str, Any]) -> None:
        child = self.child
        if child is None or child.poll() is not None:
            raise Closed(f"MCP stdio subprocess for '{self._label}' had already exited")
        data = (json.dumps(message, ensure_ascii=False) + "\n").encode()
        with self._write:
            while data:
                try:
                    data = data[child.write(data):]
                except BlockingIOError:
                    time.sleep(0.002)
                except OSError as exc:
                    if exc.errno in (errno.EPIPE, errno.EBADF):
                        raise Closed(f"MCP stdio subprocess for '{self._label}' closed its input") from exc
                    raise

    def _read(self, child: Child, deliver: Deliver, fail: Fail) -> None:
        sel = selectors.DefaultSelector()
        sel.register(child.fd, selectors.EVENT_READ)
        if child.err_fd is not None:
            sel.register(child.err_fd, selectors.EVENT_READ)
        buffer, exited_at = bytearray(), None
        try:
            while sel.get_map():
                for key, _ in sel.select(0.2):
                    chunk = read_some(key.fd)
                    if chunk is None:
                        sel.unregister(key.fd)
                    elif key.fd == child.fd:
                        buffer += chunk
                        parse_lines(buffer, deliver)
                    elif chunk:
                        self._stderr(chunk)
                if child.poll() is not None:
                    exited_at = exited_at or time.monotonic()
                    if time.monotonic() - exited_at > _LINGER_S:
                        break
        except (OSError, ValueError):
            logger.debug("MCP stdio reader for %s stopped", self._label, exc_info=True)
        finally:
            sel.close()
        code = child.poll()
        fail(None, Closed(f"MCP stdio subprocess for '{self._label}' exited"
                          + (f" with status {code}" if code is not None else "")))

    def _stderr(self, chunk: bytes) -> None:
        text = chunk.decode("utf-8", "replace")
        self.tail = (self.tail + text)[-4000:]
        if self._log is None:
            return
        try:
            self._log.parent.mkdir(parents=True, exist_ok=True)
            if self._log.exists() and self._log.stat().st_size > _STDERR_CAP:
                self._log.replace(self._log.with_suffix(".log.1"))
            with self._log.open("a", encoding="utf-8") as handle:
                handle.write("".join(f"[{self._label}] {line}\n" for line in text.splitlines()))
        except OSError:
            logger.debug("could not append to %s", self._log, exc_info=True)

    def close(self) -> None:
        child, self.child = self.child, None
        if child is None:
            return
        child.close_stdin()
        if child.wait(0.5) is None or child.members():
            child.kill(grace=1.0)
        child.close()


# --- HTTP -----------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class HttpOptions:
    url: str
    headers: Mapping[str, str]
    connect_timeout: float
    read_timeout: float
    ssl_verify: bool | str = True
    client_cert: tuple[str, ...] = ()
    bearer: Callable[[], str | None] = lambda: None


def _tls(options: HttpOptions) -> ssl.SSLContext:
    if options.ssl_verify is False:
        context = ssl._create_unverified_context()
    elif isinstance(options.ssl_verify, str):
        context = ssl.create_default_context(cafile=options.ssl_verify)
    else:
        context = ssl.create_default_context()
    if options.client_cert:
        cert, *rest = options.client_cert
        context.load_cert_chain(cert, rest[0] if rest else None, rest[1] if len(rest) > 1 else None)
    return context


def _connect(url: str, options: HttpOptions, timeout: float) -> tuple[http.client.HTTPConnection, str]:
    parts = urlsplit(url)
    host, port = parts.hostname or "", parts.port
    if parts.scheme == "https":
        conn: http.client.HTTPConnection = http.client.HTTPSConnection(host, port, timeout=timeout,
                                                                       context=_tls(options))
    else:
        conn = http.client.HTTPConnection(host, port, timeout=timeout)
    path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    return conn, path


def _headers(options: HttpOptions, extra: Mapping[str, str]) -> dict[str, str]:
    headers = {"User-Agent": "hermes-agent", **dict(options.headers), **extra}
    if (token := options.bearer()) and not any(k.lower() == "authorization" for k in headers):
        headers["Authorization"] = f"Bearer {token}"
    return headers


def events(response: http.client.HTTPResponse) -> Any:
    """`(event, data)` pairs of a `text/event-stream` body, until it ends."""
    event, data = "message", []
    while True:
        raw = response.readline()
        if not raw:
            return
        line = raw.decode("utf-8", "replace").rstrip("\r\n")
        if not line:
            if data:
                yield event, "\n".join(data)
            event, data = "message", []
        elif line.startswith(":"):
            continue
        else:
            name, _, value = line.partition(":")
            value = value[1:] if value.startswith(" ") else value
            if name == "event":
                event = value
            elif name == "data":
                data.append(value)


def _deliver_json(text: str, deliver: Deliver) -> None:
    try:
        message = json.loads(text)
    except ValueError:
        logger.debug("MCP HTTP: a body that is not JSON: %.200r", text)
        return
    for item in message if isinstance(message, list) else [message]:
        if isinstance(item, Mapping):
            deliver(item)


def _refusal(response: http.client.HTTPResponse, *, sent: bool) -> HttpRefused:
    body = response.read(2000).decode("utf-8", "replace").strip()
    return HttpRefused(response.status, body[:300], challenge=response.getheader("WWW-Authenticate") or "", sent=sent)


class StreamableHttp:
    def __init__(self, options: HttpOptions) -> None:
        self._o = options
        self.session_id: str | None = None
        self.protocol: str | None = None
        self._deliver: Deliver | None = None
        self._fail: Fail | None = None
        self._streams: set[http.client.HTTPConnection] = set()
        self._lock = threading.Lock()

    def start(self, deliver: Deliver, fail: Fail) -> None:
        self._deliver, self._fail = deliver, fail

    def send(self, message: Mapping[str, Any]) -> None:
        if "id" in message and "method" in message:
            threading.Thread(target=self._exchange, args=(message,), daemon=True, name="mcp-http-request").start()
            return
        response, conn = self._post(message)
        try:
            if response.status >= 400:
                raise _refusal(response, sent=True)
            response.read()
        finally:
            conn.close()

    def _post(self, message: Mapping[str, Any]) -> tuple[http.client.HTTPResponse, http.client.HTTPConnection]:
        extra = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        if self.session_id:
            extra["Mcp-Session-Id"] = self.session_id
        if self.protocol:
            extra["MCP-Protocol-Version"] = self.protocol
        conn, path = _connect(self._o.url, self._o, self._o.connect_timeout)
        try:
            conn.request("POST", path, body=json.dumps(message).encode(), headers=_headers(self._o, extra))
            if conn.sock is not None:
                conn.sock.settimeout(self._o.read_timeout)
            return conn.getresponse(), conn
        except OSError as exc:
            conn.close()
            raise Closed(f"could not reach the MCP server: {exc}", in_flight=False) from exc

    def _exchange(self, message: Mapping[str, Any]) -> None:
        assert self._deliver is not None and self._fail is not None
        rid = message["id"]
        try:
            response, conn = self._post(message)
        except Exception as exc:
            self._fail(rid, exc)
            return
        with self._lock:
            self._streams.add(conn)
        try:
            self._answer(response, rid)
        except Exception as exc:
            self._fail(rid, exc if isinstance(exc, (HttpRefused, Closed)) else Closed(str(exc), in_flight=True))
        finally:
            with self._lock:
                self._streams.discard(conn)
            conn.close()

    def _answer(self, response: http.client.HTTPResponse, rid: Any) -> None:
        assert self._deliver is not None and self._fail is not None
        if response.status >= 400:
            raise _refusal(response, sent=response.status not in (401, 403))
        if sid := response.getheader("Mcp-Session-Id"):
            self.session_id = sid
        kind = (response.getheader("Content-Type") or "").split(";")[0].strip().lower()
        if kind == "text/event-stream":
            for _event, data in events(response):
                _deliver_json(data, self._deliver)
        elif kind == "application/json":
            _deliver_json(response.read().decode("utf-8", "replace"), self._deliver)
        else:
            raise HttpRefused(response.status, f"unexpected content type {kind or '(none)'}", sent=True)
        self._fail(rid, Closed("the MCP server ended the response without answering", in_flight=True))

    def close(self) -> None:
        with self._lock:
            streams, self._streams = list(self._streams), set()
        for conn in streams:
            conn.close()
        if self.session_id:
            try:
                conn, path = _connect(self._o.url, self._o, 5.0)
                conn.request("DELETE", path, headers=_headers(self._o, {"Mcp-Session-Id": self.session_id}))
                conn.getresponse().read()
                conn.close()
            except OSError:
                pass


class LegacySse:
    def __init__(self, options: HttpOptions) -> None:
        self._o = options
        self._endpoint: str | None = None
        self._ready = threading.Event()
        self._conn: http.client.HTTPConnection | None = None
        self._closing = False

    def start(self, deliver: Deliver, fail: Fail) -> None:
        conn, path = _connect(self._o.url, self._o, self._o.connect_timeout)
        try:
            conn.request("GET", path, headers=_headers(self._o, {"Accept": "text/event-stream"}))
            response = conn.getresponse()
        except OSError as exc:
            conn.close()
            raise Closed(f"could not reach the MCP server: {exc}") from exc
        if response.status >= 400:
            conn.close()
            raise _refusal(response, sent=False)
        if conn.sock is not None:
            conn.sock.settimeout(self._o.read_timeout)
        self._conn = conn
        threading.Thread(target=self._read, args=(response, deliver, fail), daemon=True, name="mcp-sse").start()
        if not self._ready.wait(self._o.connect_timeout) or self._endpoint is None:
            self.close()
            raise Closed("the SSE stream named no endpoint")

    def _read(self, response: http.client.HTTPResponse, deliver: Deliver, fail: Fail) -> None:
        try:
            for event, data in events(response):
                if event == "endpoint":
                    self._endpoint = urljoin(self._o.url, data.strip())
                    self._ready.set()
                elif event == "message":
                    _deliver_json(data, deliver)
        except (OSError, ValueError, http.client.HTTPException):
            pass
        finally:
            self._ready.set()
        fail(None, Closed("the MCP SSE stream ended"))

    def send(self, message: Mapping[str, Any]) -> None:
        if self._endpoint is None:
            raise Closed("the SSE stream is not open")
        conn, path = _connect(self._endpoint, self._o, self._o.connect_timeout)
        try:
            conn.request("POST", path, body=json.dumps(message).encode(),
                         headers=_headers(self._o, {"Content-Type": "application/json"}))
            response = conn.getresponse()
            if response.status >= 400:
                raise _refusal(response, sent=True)
            response.read()
        except OSError as exc:
            raise Closed(f"could not reach the MCP server: {exc}") from exc
        finally:
            conn.close()

    def close(self) -> None:
        conn, self._conn = self._conn, None
        if conn is not None:
            if conn.sock is not None:
                with contextlib.suppress(OSError):
                    conn.sock.shutdown(2)
            conn.close()
