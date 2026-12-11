"""OAuth for `auth: oauth` servers: the token files `hermes mcp login` writes, as the `mcp` SDK's
`TokenStorage`, and the SDK's `OAuthClientProvider` over them.

The files (unchanged, so existing sign-ins keep working): `HERMES_HOME/mcp-tokens/<name>.json` holds the
token (`access_token`, `token_type`, `refresh_token`, `expires_in`, `scope`, plus `expires_at`, an absolute
epoch, and `hermes_issuer`); `<name>.client.json` the registered client; `<name>.meta.json` the
authorization server's metadata. Files are 0600 in a 0700 directory.

The provider refreshes a token that expires within a minute before sending, holding
`<name>.json.refresh.lock` across the refresh and re-reading the files under it, so two processes never
spend one refresh token twice. A hub's provider never opens a browser: a 401 spends the refresh token
once more, then raises `SignInNeeded` (the connection parks until the user signs in). `authorize()` runs
the SDK's whole flow (discovery, registration, PKCE) with a loopback redirect, and hands back the link
before anyone opens it.

The SDK is imported inside functions only; `Tokens` (the files) costs nothing to import.
"""

import contextlib
import json
import logging
import re
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

from hermes.core.fs import FileLock, write_secret

logger = logging.getLogger(__name__)

SKEW = 60.0
_SAFE = re.compile(r"[^\w\-]")
_PLACEHOLDER_REDIRECT = "http://127.0.0.1/callback"


class SignInNeeded(Exception):
    """The server wants a sign-in only the user can give (`hermes mcp login <name>`)."""


def safe_name(server: str) -> str:
    return _SAFE.sub("_", server)[:128]


def token_dir(home: Path) -> Path:
    return home / "mcp-tokens"


def _read(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _write(path: Path, data: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with contextlib.suppress(OSError):
        path.parent.chmod(0o700)
    write_secret(path, json.dumps(dict(data), indent=2).encode())


@dataclass(frozen=True, slots=True)
class Tokens:
    """One server's token files."""

    home: Path
    server: str
    url: str = ""

    def path(self, suffix: str = ".json") -> Path:
        return token_dir(self.home) / f"{safe_name(self.server)}{suffix}"

    def stored(self) -> dict[str, Any] | None:
        return _read(self.path())

    def present(self) -> bool:
        token = self.stored()
        return bool(token and token.get("access_token"))

    def due(self) -> bool:
        """The stored token expires within a minute and can be refreshed."""
        token = self.stored() or {}
        expires = token.get("expires_at")
        return bool(token.get("refresh_token")) and isinstance(expires, (int, float)) and expires - SKEW < time.time()

    def save(self, token: Mapping[str, Any], *, issuer: Any = None) -> None:
        data = {k: v for k, v in token.items() if v is not None}
        if isinstance(data.get("expires_in"), (int, float)):
            data["expires_at"] = time.time() + float(data["expires_in"])
        if issuer:
            data["hermes_issuer"] = str(issuer)
        _write(self.path(), data)

    def client(self) -> dict[str, Any] | None:
        return _read(self.path(".client.json"))

    def save_client(self, client: Mapping[str, Any]) -> None:
        _write(self.path(".client.json"), client)

    def meta(self) -> dict[str, Any] | None:
        return _read(self.path(".meta.json"))

    def save_meta(self, meta: Mapping[str, Any]) -> None:
        _write(self.path(".meta.json"), meta)

    def clear(self) -> None:
        for suffix in (".json", ".client.json", ".meta.json"):
            self.path(suffix).unlink(missing_ok=True)

    def stamp(self) -> tuple[int, int]:
        """Changes whenever another process writes the token file."""
        try:
            st = self.path().stat()
        except OSError:
            return (0, 0)
        return (st.st_mtime_ns, st.st_ino)

    def hold_refresh_lock(self) -> threading.Event:
        """Take `<name>.json.refresh.lock` on a thread of its own (the lock belongs to the thread that took
        it, and the event loop's work moves between threads); setting the returned event lets it go."""
        lock = FileLock(self.path(".json.refresh.lock"), timeout=30)
        taken, release, failed = threading.Event(), threading.Event(), []

        def hold() -> None:
            try:
                lock.acquire()
            except Exception as exc:
                failed.append(exc)
                taken.set()
                return
            taken.set()
            release.wait(120)
            lock.release()

        threading.Thread(target=hold, daemon=True, name=f"mcp-refresh-{self.server}").start()
        taken.wait()
        if failed:
            raise failed[0]
        return release


class Storage:
    """The SDK's `TokenStorage` over `Tokens`: `expires_at` on disk becomes the seconds left on read, and
    `hermes_issuer` is kept beside the token without reaching the SDK."""

    def __init__(self, tokens: Tokens, options: Mapping[str, Any]) -> None:
        self.tokens, self.options = tokens, options
        self.issuer: str | None = None

    async def get_tokens(self) -> Any:
        from mcp.shared.auth import OAuthToken

        data = self.tokens.stored()
        if not data or not data.get("access_token"):
            return None
        self.issuer = self.issuer or data.get("hermes_issuer")
        fields = {k: v for k, v in data.items() if k in OAuthToken.model_fields}
        expires = data.get("expires_at")
        if isinstance(expires, (int, float)):
            fields["expires_in"] = max(0, int(expires - SKEW - time.time()))
        try:
            return OAuthToken.model_validate(fields)
        except ValueError:
            logger.warning("MCP OAuth '%s': the stored token is unreadable; sign in again", self.tokens.server)
            return None

    async def set_tokens(self, tokens: Any) -> None:
        previous = self.tokens.stored() or {}
        self.tokens.save(tokens.model_dump(mode="json", exclude_none=True),
                         issuer=self.issuer or previous.get("hermes_issuer"))

    async def get_client_info(self) -> Any:
        from mcp.shared.auth import OAuthClientInformationFull

        data = self.tokens.client()
        if not data and self.options.get("client_id"):
            data = {"client_id": str(self.options["client_id"]),
                    **{k: self.options[k] for k in ("client_secret", "token_endpoint_auth_method")
                       if self.options.get(k)}}
        if not data or not data.get("client_id"):
            return None
        if data.get("client_secret") and not data.get("token_endpoint_auth_method"):
            data = {**data, "token_endpoint_auth_method": "client_secret_post"}   # what a secret meant before
        try:
            return OAuthClientInformationFull.model_validate(data)
        except ValueError:
            return None

    async def set_client_info(self, client_info: Any) -> None:
        self.tokens.save_client(client_info.model_dump(mode="json", exclude_none=True))


def _metadata(tokens: Tokens) -> Any:
    """`.meta.json` as the SDK's `OAuthMetadata`. An old file may hold only `token_endpoint`: the
    required fields it lacks are named after the token endpoint's origin."""
    from urllib.parse import urlsplit

    from mcp.shared.auth import OAuthMetadata

    meta = tokens.meta() or {}
    endpoint = meta.get("token_endpoint")
    if not endpoint:
        return None
    parts = urlsplit(str(endpoint))
    origin = f"{parts.scheme}://{parts.netloc}"
    issuer = meta.get("issuer") or (tokens.stored() or {}).get("hermes_issuer") or origin
    try:
        return OAuthMetadata.model_validate({"authorization_endpoint": f"{origin}/authorize", **meta,
                                             "issuer": issuer})
    except ValueError:
        return None


@cache
def _provider_class() -> type:
    """The SDK's provider with this tree's files, refresh lock and (for hubs) no browser."""
    import anyio
    from mcp.client.auth import OAuthClientProvider

    class Provider(OAuthClientProvider):
        tokens: Tokens
        interactive: bool
        seen: tuple[int, int]

        async def _initialize(self) -> None:
            await super()._initialize()
            self.seen = self.tokens.stamp()
            current = self.context.current_tokens
            if current is not None and current.expires_in is not None:
                self.context.token_expiry_time = time.time() + current.expires_in if current.expires_in > 0 \
                    else time.time() - 1
            if self.context.oauth_metadata is None:
                self.context.oauth_metadata = _metadata(self.tokens)

        async def _handle_token_response(self, response: Any) -> None:
            meta = self.context.oauth_metadata
            storage = self.context.storage
            if meta is not None and isinstance(storage, Storage):
                storage.issuer = str(meta.issuer)
            await super()._handle_token_response(response)
            if meta is not None:
                self.tokens.save_meta(meta.model_dump(mode="json", exclude_none=True))

        async def _auth_flow(self, request: Any) -> Any:
            if self.tokens.stamp() != getattr(self, "seen", None):
                self._initialized = False                # a sign-in or a refresh by another process
            retried = False
            while True:
                release = None
                if self.tokens.due() or retried:
                    release = await anyio.to_thread.run_sync(self.tokens.hold_refresh_lock)
                    self._initialized = False            # re-read under the lock: a peer may have refreshed
                    if retried:
                        await self._initialize()
                        self.context.token_expiry_time = time.time() - 1
                flow = super()._auth_flow(request)
                try:
                    out = await flow.__anext__()
                    while True:
                        if out is request and release is not None:
                            release.set()
                            release = None
                        response = yield out
                        if out is request and response.status_code == 401 and not self.interactive:
                            break
                        out = await flow.asend(response)
                except StopAsyncIteration:
                    return
                finally:
                    if release is not None:
                        release.set()
                    await flow.aclose()
                if retried or not self.context.can_refresh_token():
                    raise SignInNeeded(f"MCP server '{self.tokens.server}' needs a sign-in "
                                       f"(hermes mcp login {self.tokens.server})")
                retried = True                           # a 401 never ran the call: refresh once, send again

    return Provider


def provider(tokens: Tokens, options: Mapping[str, Any], *, redirect: str = _PLACEHOLDER_REDIRECT,
             redirect_handler: Any = None, callback_handler: Any = None) -> Any:
    """An httpx2 `Auth` for one server. Without handlers it is a hub's: refresh only, never a browser."""
    from mcp.shared.auth import OAuthClientMetadata

    metadata = OAuthClientMetadata.model_validate({
        "client_name": str(options.get("client_name") or "Hermes Agent"), "redirect_uris": [redirect],
        "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
        "token_endpoint_auth_method": str(options.get("token_endpoint_auth_method") or "none"),
        **({"scope": str(options["scope"])} if options.get("scope") else {})})
    made = _provider_class()(tokens.url, metadata, Storage(tokens, options), redirect_handler=redirect_handler,
                             callback_handler=callback_handler)
    made.tokens, made.interactive = tokens, redirect_handler is not None
    return made


# --- signing in from nothing ----------------------------------------------------------------------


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
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from urllib.parse import parse_qsl, urlsplit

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

    async def code_back() -> Any:
        import anyio
        from mcp.shared.auth import AuthorizationCodeResult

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


def _sign_in(tokens: Tokens, auth: Any, done: threading.Event, error: list[str], wait: float, httpd: Any,
             linked: threading.Event) -> None:
    """Connect once with the interactive provider: the server's 401 starts the SDK's flow; the session is
    closed as soon as it is live (the hub connects on its own afterwards)."""
    from hermes.tools.mcp.client import session as client
    from hermes.tools.mcp.client.runtime import Runtime
    from hermes.tools.mcp.config import ServerConfig, Transport

    runtime = Runtime(f"mcp-oauth-{tokens.server}")
    config = ServerConfig(name=tokens.server, transport=Transport.HTTP, url=tokens.url, oauth=True,
                          connect_timeout=wait)
    try:
        client.connect(client.Plan(config, auth=auth), runtime, wait=wait).close()
    except Exception as exc:
        if not tokens.present() or not linked.is_set():
            error.append(str(client.explain(exc)) or type(exc).__name__)
    finally:
        done.set()
        httpd.shutdown()
        httpd.server_close()
        runtime.close()
