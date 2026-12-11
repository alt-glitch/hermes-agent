"""Signing in from nothing: `authorize()` runs the SDK's whole OAuth flow (discovery, registration, PKCE)
against a server with a loopback redirect, and hands back the link before anyone opens it."""

import threading
from collections.abc import Mapping
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlsplit

import anyio
from mcp.shared.auth import AuthorizationCodeResult

from hermes.tools.mcp.client import session
from hermes.tools.mcp.client.attempt import Http, Plan
from hermes.tools.mcp.client.oauth import Provider, provider
from hermes.tools.mcp.client.runtime import Runtime
from hermes.tools.mcp.client.tokens import SignInNeeded, Tokens
from hermes.tools.mcp.config import ServerConfig, Transport


@dataclass(frozen=True, slots=True)
class Started:
    """An authorization waiting for the user: open `url`; `done` is set when the code came back and the
    tokens are on disk (or the wait ended), `error` says why it failed."""

    url: str
    done: threading.Event
    error: list[str]


def authorize(home: Path, server: str, url: str, options: Any = None, *, wait: float = 600.0) -> Started:
    """Start the browser sign-in: the SDK's flow against the server, PKCE, a loopback redirect, dynamic
    client registration unless `oauth.client_id` is configured. Returns once the link is known."""
    options = options if isinstance(options, Mapping) else {}
    if not url:
        raise ValueError(f"MCP server '{server}' has no url; only remote servers sign in with OAuth")
    link: list[str] = []
    linked, done, error, got = threading.Event(), threading.Event(), [], {}

    class Callback(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_GET(self) -> None:
            query = dict(parse_qsl(urlsplit(self.path).query))
            ok = "code" in query
            self.send_response(200 if ok else 400)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"Signed in; you can close this tab." if ok else b"Sign-in failed.")
            if ok or "error" in query:
                got.update(query)
                arrived.set()

    arrived = threading.Event()
    host = str(options.get("redirect_host") or "127.0.0.1")
    httpd = ThreadingHTTPServer((host, int(options.get("redirect_port") or 0)), Callback)
    redirect = str(options.get("redirect_uri") or f"http://{host}:{httpd.server_address[1]}/callback")

    async def to_browser(authorization_url: str) -> None:
        link.append(authorization_url)
        linked.set()

    async def code_back() -> AuthorizationCodeResult:
        if not await anyio.to_thread.run_sync(arrived.wait, wait, abandon_on_cancel=True) or "code" not in got:
            raise SignInNeeded(got.get("error_description") or got.get("error") or "the sign-in was not completed")
        return AuthorizationCodeResult(code=got["code"], state=got.get("state"), iss=got.get("iss"))

    tokens = Tokens(home, server, url)
    auth = provider(tokens, options, redirect=redirect, redirect_handler=to_browser, callback_handler=code_back)
    threading.Thread(target=httpd.serve_forever, daemon=True, name=f"mcp-oauth-callback-{server}").start()
    threading.Thread(target=_sign_in, args=(tokens, auth, done, error, wait, httpd, linked), daemon=True,
                     name=f"mcp-oauth-{server}").start()
    while not linked.wait(0.05):
        if done.is_set():
            raise ValueError(f"MCP server '{server}': the sign-in could not start: "
                             + (error[0] if error else "the server did not ask for one"))
    return Started(link[0], done, error)


def _sign_in(tokens: Tokens, auth: Provider, done: threading.Event, error: list[str], wait: float,
             httpd: ThreadingHTTPServer, linked: threading.Event) -> None:
    """Connect once with the interactive provider: the server's 401 starts the SDK's flow; the session is
    closed as soon as it is live (the hub connects on its own afterwards)."""
    runtime = Runtime(f"mcp-oauth-{tokens.server}")
    config = ServerConfig(name=tokens.server, transport=Transport.HTTP, url=tokens.url, oauth=True,
                          connect_timeout=wait)
    try:
        session.connect(Plan(config, Http(auth=auth)), runtime, wait=wait).close()
    except Exception as exc:
        if not tokens.present() or not linked.is_set():
            error.append(str(session.explain(exc)) or type(exc).__name__)
    finally:
        done.set()
        httpd.shutdown()
        httpd.server_close()
        runtime.close()
