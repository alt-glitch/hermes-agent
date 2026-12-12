"""The loopback redirect listener (RFC 8252) and the hints around it, standard library only.

Spotify sends the browser back to the redirect URI with `?code=...&state=...`; this listener, bound before
the authorize URL is shown, takes the first GET on the redirect path and answers a page saying the tab can
close. An `https://` redirect URI is served with a self-signed certificate for 127.0.0.1 (made once and kept
in the plugin's data folder), for Spotify dashboards that refuse the http form.
"""

import os
import socket
import ssl
import sys
import threading
import webbrowser
from collections.abc import Mapping
from contextlib import suppress
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from socketserver import ThreadingMixIn
from typing import Any
from urllib.parse import parse_qs, urlparse

from .auth import AuthError

OAUTH_OVER_SSH_DOCS_URL = "https://hermes-agent.nousresearch.com/docs/guides/oauth-over-ssh"
_CONSOLE_BROWSERS = frozenset({"www-browser", "links", "links2", "elinks", "lynx", "w3m", "browsh"})
# Browser-only remote consoles that set neither SSH_CLIENT nor SSH_TTY.
_REMOTE_IDE_ENV_VARS = ("CLOUD_SHELL", "CODESPACES", "CODESPACE_NAME", "GITPOD_WORKSPACE_ID", "REPL_ID",
                        "STACKBLITZ")


def is_remote_session(environ: Mapping[str, str]) -> bool:
    """The browser is probably on another machine (SSH, a cloud shell), so a loopback redirect needs a tunnel."""
    return bool(environ.get("SSH_CLIENT") or environ.get("SSH_TTY")
                or any(environ.get(v) for v in _REMOTE_IDE_ENV_VARS))


def _console_browser(value: str) -> bool:
    token = value.strip().split()[0] if value.strip() else ""
    return os.path.basename(token).lower() in _CONSOLE_BROWSERS


def can_open_graphical_browser(environ: Mapping[str, str]) -> bool:
    """True only when a graphical browser is likely to open (a text-mode one would take over the terminal)."""
    browser = environ.get("BROWSER", "")
    if browser and _console_browser(browser):
        return False
    if sys.platform.startswith("linux") and not (environ.get("DISPLAY") or environ.get("WAYLAND_DISPLAY") or browser):
        return False
    try:
        controller = webbrowser.get()
    except Exception:
        return False
    name = getattr(controller, "name", "") or getattr(controller, "basename", "") or ""
    return not (name and _console_browser(name))


def print_ssh_hint(redirect_uri: str, environ: Mapping[str, str], *, docs_url: str | None = None) -> None:
    """On a remote session, print the port forward the redirect needs to reach this machine."""
    if not is_remote_session(environ):
        return
    parsed = urlparse(redirect_uri)
    try:
        port = parsed.port
    except ValueError:
        return
    if (parsed.hostname or "") not in {"127.0.0.1", "::1", "localhost"} or not port:
        return
    try:
        hostname = socket.gethostname() or "<this-host>"
    except OSError:
        hostname = "<this-host>"
    who = f"{environ.get('USER') or environ.get('LOGNAME') or '<user>'}@{hostname}"
    divider = "-" * 60
    print(f"\n{divider}\nRemote session detected — SSH tunnel required\n{divider}\n"
          f"Hermes is waiting for the OAuth callback on {redirect_uri}\n"
          "but your browser is on a different machine. Run this command\n"
          "in a NEW terminal on your local machine BEFORE opening the URL:\n\n"
          f"  ssh -N -L {port}:127.0.0.1:{port} {who}\n\n"
          "Then open the authorize URL above in your local browser.")
    if docs_url:
        print(f"Provider docs:      {docs_url}")
    print(f"SSH/jump-box guide: {OAUTH_OVER_SSH_DOCS_URL}\n{divider}\n")


def validate_redirect_uri(redirect_uri: str) -> tuple[str, int, str]:
    parsed = urlparse(redirect_uri)
    host = parsed.hostname or ""
    try:
        port = parsed.port
    except ValueError:
        port = None
    problem = ("must use http:// or https:// on 127.0.0.1/localhost." if parsed.scheme not in {"http", "https"}
               else "must point to localhost or 127.0.0.1." if host not in {"127.0.0.1", "localhost"}
               else "must include a valid localhost port." if not port
               else None)
    if problem or port is None:
        raise AuthError(f"Spotify PKCE redirect_uri {problem}", "spotify_redirect_invalid")
    return host, port, parsed.path or "/"


class _Server(ThreadingMixIn, HTTPServer):
    """One daemon thread per connection (an idle browser preconnect never delays the redirect), and closing
    also ends idle keep-alive connections, so a second login on the same port is not answered by the old one."""

    daemon_threads = True
    allow_reuse_address = True
    quiet = False

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self._open: set[Any] = set()
        self._open_lock = threading.Lock()
        super().__init__(*args, **kwargs)

    def handle_error(self, request: Any, client_address: Any) -> None:
        if not self.quiet:
            super().handle_error(request, client_address)

    def process_request(self, request: Any, client_address: Any) -> None:
        with self._open_lock:
            self._open.add(request)
        super().process_request(request, client_address)

    def shutdown_request(self, request: Any) -> None:
        with self._open_lock:
            self._open.discard(request)
        super().shutdown_request(request)

    def server_close(self) -> None:
        super().server_close()
        with self._open_lock:
            still_open, self._open = self._open, set()
        for request in still_open:
            with suppress(OSError):
                request.shutdown(socket.SHUT_RD)


_PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>Hermes · Spotify</title></head>
<body style="font-family: system-ui, sans-serif; margin: 4em auto; max-width: 32em"><h1>{title}</h1><p>{text}</p>
</body></html>"""


def _handler(expected_path: str, result: dict[str, Any], done: threading.Event) -> type[BaseHTTPRequestHandler]:
    lock = threading.Lock()

    class Callback(BaseHTTPRequestHandler):
        timeout = 60

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path != expected_path:
                self.send_response(404)
                self.end_headers()
                self.wfile.write(b"Not found.")
                return
            params = parse_qs(parsed.query)
            with lock:
                # Claim the first redirect before replying, without blocking a second browser connection.
                first = not (result["code"] or result["error"]) and bool(params.get("code") or params.get("error"))
                if first:
                    result.update({key: params.get(key, [None])[0] for key in result})
                failed = result["error"]
            try:
                self._reply(bool(failed))
            except ConnectionError:
                # Closing the tab does not invalidate a redirect that has already arrived.
                pass
            finally:
                # A refused login can exit immediately and terminate this daemon thread.
                if first:
                    done.set()

        def _reply(self, failed: bool) -> None:
            page = _PAGE.format(title="Spotify authorization failed" if failed else "Spotify authorization received",
                                text="Return to the terminal for details." if failed
                                else "You can close this tab and return to Hermes.").encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(page)))
            self.end_headers()
            self.wfile.write(page)

        def log_message(self, format: str, *args: Any) -> None:
            return

    return Callback


class Listener:
    """The redirect URI, bound and served from the moment it is made (before the authorize URL is shown, so
    the browser can never come back to a port nobody listens on). `wait` returns what the browser brought
    back, and always closes."""

    def __init__(self, redirect_uri: str, tls_dir: Path) -> None:
        host, port, path = validate_redirect_uri(redirect_uri)
        self.result: dict[str, Any] = {"code": None, "state": None, "error": None, "error_description": None}
        self.done = threading.Event()
        try:
            self.server = _Server((host, port), _handler(path, self.result, self.done))
        except OSError as error:
            raise AuthError(f"Could not bind callback server on {host}:{port}: {error}",
                            "spotify_callback_bind_failed") from None
        if urlparse(redirect_uri).scheme == "https":
            try:
                context = tls_context(tls_dir)
            except BaseException:
                self.server.server_close()
                raise
            # The handshake runs on the connection's own thread (its first read), so a stalled probe cannot
            # hold up the accept loop; its noise is dropped, not printed as tracebacks.
            self.server.socket = context.wrap_socket(self.server.socket, server_side=True,
                                                     do_handshake_on_connect=False)
            self.server.quiet = True
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=1.0)

    def wait(self, timeout_seconds: float = 180.0) -> dict[str, Any]:
        try:
            if self.done.wait(max(5.0, timeout_seconds)):
                return self.result
        finally:
            self.close()
        raise AuthError("Authorization timed out waiting for the local callback.", "spotify_callback_timeout")


def _server_context() -> ssl.SSLContext:
    """A server-side context from the standard library's own `SSLContext`, even when a TLS shim replaced
    `ssl.SSLContext` with a subclass that verifies peers (there is no peer certificate on a server socket)."""
    cls = next((c for c in ssl.SSLContext.__mro__ if c.__module__ == "ssl"), ssl.SSLContext)
    return cls(ssl.PROTOCOL_TLS_SERVER)


def tls_context(directory: Path) -> ssl.SSLContext:
    """The loopback listener's TLS context, with a self-signed certificate for 127.0.0.1 and localhost.

    Made once and kept in *directory* (key 0600). A kept pair that no longer loads is made again once, so a
    truncated or swapped pair cannot wedge login until someone deletes it by hand."""
    from .selfsigned import write_pair

    cert, key = directory / "cert.pem", directory / "key.pem"

    def load() -> ssl.SSLContext:
        context = _server_context()
        context.load_cert_chain(certfile=str(cert), keyfile=str(key))
        return context

    if not (cert.exists() and key.exists()):
        write_pair(cert, key)
        return load()
    try:
        return load()
    except (ssl.SSLError, OSError):
        write_pair(cert, key)
        return load()
