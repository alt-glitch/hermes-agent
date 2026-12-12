"""What every sign-in flow shares: the terminal it talks to, the HTTP it speaks, PKCE, the RFC 8628
device-code poll, and the one-shot loopback server a browser redirect lands on.

A flow never prints or reads directly: it gets a `Console`, so a test drives it through stdin and a
command prints exactly what `main` prints. HTTP goes through a `Post` (`oauth.TokenRequest` ->
`oauth.TokenReply`), so a flow can be pointed at a local stand-in.
"""

import base64
import hashlib
import json
import os
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse

from hermes.core import tls
from hermes.core.units import EpochSeconds, Seconds, epoch_seconds, seconds
from hermes.model.credentials.login.callback_page import HEADERS as PAGE_HEADERS
from hermes.model.credentials.login.callback_page import provider_page
from hermes.model.credentials.oauth import NotSent, Post, TokenReply, TokenRequest
from hermes.model.errors import wait_seconds

DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"
REMOTE_VARS = (
    "SSH_CLIENT",
    "SSH_TTY",
    "CLOUD_SHELL",
    "CODESPACES",
    "CODESPACE_NAME",
    "GITPOD_WORKSPACE_ID",
    "REPL_ID",
    "STACKBLITZ",
)
CONSOLE_BROWSERS = frozenset({"w3m", "lynx", "links", "links2", "elinks", "www-browser", "browsh"})


@dataclass(frozen=True, slots=True)
class DeviceCode:
    """Open *url* and type *user_code* there; Hermes polls until it is approved. *expires_in*: how long
    the code stays good, when the provider says."""

    url: str
    user_code: str
    expires_in: Seconds | None = None


@dataclass(frozen=True, slots=True)
class Redirect:
    """Open *url*; the browser comes back to the local *callback* when the person approves."""

    url: str
    callback: str
    expires_in: Seconds | None = None


@dataclass(frozen=True, slots=True)
class OpenPage:
    """Open *url*; what it shows is pasted back (the question follows)."""

    url: str


type Visit = DeviceCode | Redirect | OpenPage
"""A page the person must visit, and how Hermes learns they are done there."""


@dataclass(frozen=True, slots=True)
class Tls:
    """How the Portal's certificate is checked (`main`'s `tls` block of a Nous login)."""

    insecure: bool = False
    ca_bundle: str = ""    # "" = the machine's trust store

    @property
    def verify(self) -> bool | str:
        return False if self.insecure else (self.ca_bundle or True)

    def block(self) -> dict[str, object]:
        held = self.ca_bundle if not self.insecure and self.ca_bundle else None
        return {"insecure": self.insecure, "ca_bundle": held}


class Cancelled(Exception):
    """The sign-in was cancelled by the one who started it (`Attempt.cancel`, Ctrl+C)."""


class LoginFailed(Exception):
    """A sign-in that ended without credentials (`main`'s `AuthError`): the message, the provider,
    an error code, and whether the user must sign in again."""

    def __init__(self, message: str, *, provider: str, code: str = "", relogin: bool = False) -> None:
        super().__init__(message)
        self.provider, self.code, self.relogin = provider, code, relogin


class Unreachable(OSError):
    """The request did not get an answer (refused, no route, timed out, TLS failed)."""


def wall_clock() -> EpochSeconds:
    return epoch_seconds(time.time())


def _warn(line: str) -> None:
    import sys

    sys.stdout.flush()
    sys.stderr.write(line + "\n")


def _open_browser(url: str) -> bool:
    import webbrowser

    return webbrowser.open(url)


@dataclass(frozen=True, slots=True)
class Console:
    """The user's terminal and clock as a flow sees them."""

    say: Callable[[str], None] = print
    warn: Callable[[str], None] = _warn
    ask: Callable[[str], str] = input
    secret: Callable[[str], str] = input
    open_url: Callable[[str], bool] = _open_browser
    sleep: Callable[[Seconds], None] = time.sleep
    monotonic: Callable[[], float] = time.monotonic
    now: Callable[[], EpochSeconds] = wall_clock
    environ: Mapping[str, str] = field(default_factory=dict)
    show: Callable[[Visit], None] = lambda visit: None     # a client that draws its own screen listens here
    stop: threading.Event | None = None                     # set: every wait ends with `Cancelled`

    @property
    def remote(self) -> bool:
        """SSH, or a browser-only cloud shell: a browser here would open on the wrong machine."""
        return any(self.environ.get(name) for name in REMOTE_VARS)

    @property
    def graphical(self) -> bool:
        """A graphical browser is likely to open (not a text browser taking over the terminal)."""
        import sys
        import webbrowser

        browser = self.environ.get("BROWSER", "")
        if browser and _console_browser(browser):
            return False
        if sys.platform.startswith("linux") and not (
            self.environ.get("DISPLAY") or self.environ.get("WAYLAND_DISPLAY") or browser
        ):
            return False
        try:
            controller = webbrowser.get()
        except webbrowser.Error:
            return False
        name = getattr(controller, "name", "") or getattr(controller, "basename", "") or ""
        return not (name and _console_browser(name))


def _console_browser(value: str) -> bool:
    token = value.strip().split()[0] if value.strip() else ""
    return os.path.basename(token).lower() in CONSOLE_BROWSERS


# HTTP -----------------------------------------------------------------------------------------


def transport(verify: bool | str = True) -> Post:
    """A `Post` over the standard library. *verify*: False skips TLS checks, a path names a CA bundle."""
    import socket
    import urllib.error
    import urllib.request

    context = tls.context(os.environ, verify=verify is not False,
                          ca_bundle=verify if isinstance(verify, str) and verify else None)

    def post(request: TokenRequest) -> TokenReply:
        body = request.body if request.method != "GET" else None
        outgoing = urllib.request.Request(request.url, data=body, method=request.method)
        for key, value in request.headers:
            # A redirect must never carry the login's bearer or shared secret to a second endpoint.
            outgoing.add_unredirected_header(key, value)
        try:
            with urllib.request.urlopen(outgoing, timeout=request.timeout, context=context) as reply:
                return TokenReply(reply.status, reply.read(1 << 20), dict(reply.headers))
        except urllib.error.HTTPError as error:
            return TokenReply(error.code, error.read(1 << 20), dict(error.headers or {}))
        except urllib.error.URLError as error:
            if isinstance(error.reason, ConnectionRefusedError | socket.gaierror):
                raise NotSent(str(error.reason)) from error
            raise Unreachable(str(error.reason)) from error
        except (TimeoutError, ConnectionError) as error:
            raise Unreachable(str(error)) from error

    return post


def form(
    url: str, fields: Mapping[str, str], timeout: Seconds, *, headers: Mapping[str, str] | None = None
) -> TokenRequest:
    sent = {"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json", **(headers or {})}
    return TokenRequest(url, tuple(sent.items()), urlencode(fields).encode(), timeout)


def json_body(
    url: str, fields: Mapping[str, object], timeout: Seconds, *, headers: Mapping[str, str] | None = None
) -> TokenRequest:
    sent = {"Content-Type": "application/json", "Accept": "application/json", **(headers or {})}
    return TokenRequest(url, tuple(sent.items()), json.dumps(fields).encode(), timeout)


def get(url: str, timeout: Seconds) -> TokenRequest:
    return TokenRequest(url, (("Accept", "application/json"),), b"", timeout, method="GET")


def reply_json(reply: TokenReply) -> Any:
    try:
        return json.loads(reply.body)
    except ValueError:
        return None


REASONS = {
    400: "Bad Request",
    401: "Unauthorized",
    403: "Forbidden",
    404: "Not Found",
    408: "Request Timeout",
    409: "Conflict",
    429: "Too Many Requests",
    500: "Internal Server Error",
    502: "Bad Gateway",
    503: "Service Unavailable",
    504: "Gateway Timeout",
}


def status_text(reply: TokenReply, url: str) -> str:
    """The text of an HTTP status error as `main`'s HTTP client words it."""
    kind = "Client error" if reply.status < 500 else "Server error"
    return (
        f"{kind} '{reply.status} {REASONS.get(reply.status, '')}' for url '{url}'\n"
        f"For more information check: https://developer.mozilla.org/en-US/docs/Web/HTTP/Status/{reply.status}"
    )


def retry_after(reply: TokenReply, *, now: EpochSeconds | None = None) -> Seconds | None:
    return wait_seconds(reply.header("Retry-After"), epoch_seconds(time.time()) if now is None else now)


# PKCE -----------------------------------------------------------------------------------------


def pkce_verifier(length: int = 64) -> str:
    return base64.urlsafe_b64encode(os.urandom(length)).decode("ascii").rstrip("=")[:128]


def pkce_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("utf-8")).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


# The device-code poll (RFC 8628) --------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class DevicePoll:
    """One provider's poll: the request to send, and how its answers turn into failures."""

    request: Callable[[], TokenRequest]
    expires_in: Seconds
    interval: Seconds
    success: Callable[[dict[str, Any]], None]
    error: Callable[[TokenReply, dict[str, Any]], Exception]
    non_json: Callable[[TokenReply], Exception]
    timeout: Callable[[], Exception]


def poll_device(console: Console, post: Post, poll: DevicePoll) -> dict[str, Any]:
    """Poll until the user approves, the server refuses, or the code runs out. A throttled or
    failing edge (408, 429, 5xx, a mitigated 403) without a JSON body backs off instead of failing."""
    deadline = console.monotonic() + max(1.0, poll.expires_in)
    interval, backoff = poll.interval, 0.0
    while console.monotonic() < deadline:
        reply = post(poll.request())
        if reply.status == 200:
            payload = reply_json(reply)
            payload = payload if isinstance(payload, dict) else {}
            poll.success(payload)
            return payload
        payload = reply_json(reply)
        if not isinstance(payload, dict):
            mitigated = reply.status == 403 and reply.header("x-vercel-mitigated")
            if reply.status in (408, 429) or reply.status >= 500 or mitigated:
                after = retry_after(reply)
                backoff = (
                    min(max(interval, after), 60) if after is not None else min(max(backoff * 2, interval * 2, 5), 60)
                )
                console.sleep(seconds(max(0.0, min(backoff, deadline - console.monotonic()))))
                continue
            raise poll.non_json(reply)
        backoff = 0.0
        code = str(payload.get("error") or "")
        if code == "authorization_pending":
            console.sleep(seconds(min(interval, max(0.0, deadline - console.monotonic()))))
            continue
        if code == "slow_down":
            interval = min(interval + 1, 30)
            console.sleep(seconds(interval))
            continue
        raise poll.error(reply, payload)
    raise poll.timeout()


def device_instructions(
    console: Console, url: str, user_code: str, *, open_browser: bool, dash: str = "--", swallow: bool = False,
    expires_in: Seconds | None = None,
) -> None:
    console.show(DeviceCode(url, user_code, expires_in))
    console.say("")
    console.say("To continue:")
    console.say(f"  1. Open: {url}")
    console.say(f"  2. If prompted, enter code: {user_code}")
    if not open_browser:
        return
    try:
        opened = console.open_url(url)
    except Exception:
        if not swallow:
            raise
        opened = False
    console.say(
        "  (Opened browser for verification)"
        if opened
        else f"  Could not open browser automatically {dash} use the URL above."
    )


# The loopback redirect ------------------------------------------------------------------------


class Loopback:
    """A local server that waits for one browser redirect to *path* and keeps its query.

    Bound when made (port 0 = the system picks), so the redirect URI names a port this process owns.
    Any other path is a 404 and leaves the result alone: a nonce in the path can stand in for `state`."""

    def __init__(self, host: str, port: int, path: str, page: Callable[[str | None], bytes]) -> None:
        self.result: dict[str, str | None] = {"code": None, "state": None, "error": None, "error_description": None}
        lock, result, done = threading.Lock(), self.result, threading.Event()
        self.done = done

        class Handler(BaseHTTPRequestHandler):
            timeout = 60

            def do_GET(self) -> None:
                parsed = urlparse(self.path)
                if parsed.path != path:
                    self.send_response(404)
                    self.end_headers()
                    self.wfile.write(b"Not found.")
                    return
                params = parse_qs(parsed.query)
                with lock:
                    result.update({k: params.get(k, [None])[0] for k in result})
                body = page(result["error"])
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                for name, value in PAGE_HEADERS.items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(body)
                if result["code"] or result["error"]:
                    done.set()

            def log_message(self, format: str, *args: object) -> None:
                return

        class Server(ThreadingHTTPServer):
            allow_reuse_address = True
            daemon_threads = True

        self.server = Server((host, port), Handler)
        self.port = self.server.server_address[1]

    def wait(self, seconds: Seconds, stop: threading.Event | None = None) -> dict[str, str | None] | None:
        """The redirect's query, or None when *seconds* pass first; `Cancelled` when *stop* is set."""
        thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
        thread.start()
        deadline = time.monotonic() + max(5.0, seconds)
        try:
            while not self.done.wait(min(0.2, max(0.0, deadline - time.monotonic()))):
                if stop is not None and stop.is_set():
                    raise Cancelled()
                if time.monotonic() >= deadline:
                    return None
            return self.result
        finally:
            self.server.shutdown()
            self.server.server_close()
            thread.join(timeout=1.0)


def callback_page(provider: str) -> Callable[[str | None], bytes]:
    """The page the browser shows after the redirect (`main`'s branded card)."""
    return lambda error: provider_page(provider, error).encode("utf-8")


def query_url(base: str, params: Mapping[str, str]) -> str:
    return f"{base}?{urlencode(params)}"
