"""The `mcp` SDK's OAuth over this tree's token files (`client.tokens`): `Storage`, the SDK's `TokenStorage`,
and `provider()`, its `OAuthClientProvider`.

The provider refreshes a token that expires within a minute before sending, holding
`<name>.json.refresh.lock` across the refresh and re-reading the files under it, so two processes never
spend one refresh token twice. A hub's provider never opens a browser: a 401 spends the refresh token
once more, then raises `SignInNeeded` (the connection parks until the user signs in).
"""

import logging
<<<<<<< HEAD
import math
import re
import threading
import time
import urllib.error
import urllib.parse
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
=======
import time
from collections.abc import Mapping
>>>>>>> rw-tools
from typing import Any
from urllib.parse import urlsplit

<<<<<<< HEAD
from hermes.core.fs import FileLock, write_secret
from hermes.core.profiles.ownership import ProfileOwner

logger = logging.getLogger(__name__)

SKEW = 60.0
_SAFE = re.compile(r"[^\w\-]")


def safe_name(server: str) -> str:
    return _SAFE.sub("_", server).strip("_")[:128] or "default"


def token_dir(home: Path) -> Path:
    return home / "mcp-tokens"


def _read(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None

=======
import anyio
import httpx2
from mcp.client.auth import OAuthClientProvider
from mcp.shared.auth import OAuthClientInformationFull, OAuthClientMetadata, OAuthMetadata, OAuthToken
>>>>>>> rw-tools

from hermes.tools.mcp.client.tokens import SKEW, SignInNeeded, Tokens

logger = logging.getLogger(__name__)

<<<<<<< HEAD
class Tokens:
    def __init__(self, home: Path, server: str, url: str = "") -> None:
        self.home, self.server, self.url = home, server, url
        self.owner = ProfileOwner.bind(home)
=======
PLACEHOLDER_REDIRECT = "http://127.0.0.1/callback"
>>>>>>> rw-tools


<<<<<<< HEAD
    def stored(self) -> dict[str, Any] | None:
        return None if self.owner.problem() else _read(self._path(".json"))
=======
class Storage:
    """The SDK's `TokenStorage` over `Tokens`: `expires_at` on disk becomes the seconds left on read, and
    `hermes_issuer` is kept beside the token without reaching the SDK."""
>>>>>>> rw-tools

    def __init__(self, tokens: Tokens, options: Mapping[str, Any]) -> None:
        self.tokens, self.options = tokens, options
        self.issuer: str | None = None

    async def get_tokens(self) -> OAuthToken | None:
        data = self.tokens.stored()
        if not data or not data.get("access_token"):
            return None
<<<<<<< HEAD
        expires = token.get("expires_at")
        due = isinstance(expires, (int, float)) and expires - SKEW < time.time() and token.get("refresh_token")
        if due:
            refreshed = self.refresh(stale=str(token["access_token"]))
            current = self.stored()
            if not current or (not refreshed and current != token):
                return None
            token = current
        if self.owner.problem():
            return None
        return str(token.get("access_token") or "") or None

    def _grant(self) -> tuple[dict[str, Any], ...]:
        return tuple(_read(self._path(suffix)) or {} for suffix in
                     (".json", ".client.json", ".meta.json", ".client-binding.json"))

    def refresh(self, *, stale: str | None = None) -> bool:
        """Spend the refresh token once. True when a new access token is on disk."""
        path = self._path(".json")
        if self.owner.problem() or not path.exists():
            return False
        with FileLock(self._path(".json.refresh.lock"), timeout=30):
            if self.owner.problem():
                return False
            binding = self._path(".client-binding.lock")
            with FileLock(binding, timeout=30):
                if self.owner.problem():
                    return False
                snapshot = self._grant()
            token, client, meta, _ = snapshot
            if stale is not None and token.get("access_token") not in (None, stale):
                return True                                  # another process refreshed meanwhile
            if not token.get("refresh_token") or not client.get("client_id"):
                return False
            found = discover(self.url, self.owner) if self.url and not meta.get("token_endpoint") else None
            endpoint = str((found or meta).get("token_endpoint") or "")
            if not endpoint or self.owner.problem() or self._grant() != snapshot:
                return False
            try:
                fresh = _post_form(endpoint, {"grant_type": "refresh_token", "refresh_token": token["refresh_token"]},
                                   client)
            except Exception as exc:
                logger.warning("MCP OAuth '%s': token refresh failed: %s", self.server, exc)
                return False
            # A refresh may rotate the remote grant. Never overwrite a new owner's login.
            if self.owner.problem():
                logger.warning("MCP OAuth '%s': profile changed during refresh; sign in again.", self.server)
                return False
            # Serialize just the commit with login and logout. A network wait must not block either.
            with FileLock(binding, timeout=30):
                if self.owner.problem() or self._grant() != snapshot:
                    return False
                if found:
                    _write(self._path(".meta.json"), found)
                self.save({"refresh_token": token["refresh_token"], **fresh}, issuer=token.get("hermes_issuer"))
                return True

    def save(self, token: dict[str, Any], *, issuer: Any = None) -> None:
        self.owner.check()
        data = {k: v for k, v in token.items() if v is not None}
        if isinstance(data.get("expires_in"), (int, float)):
            data["expires_at"] = time.time() + float(data["expires_in"])
        if issuer:
            data["hermes_issuer"] = issuer
        _write(self._path(".json"), data)

    def clear(self, *, forget: bool = False) -> None:
        self.owner.check()
        if not self._path(".json").parent.is_dir():
            return
        with FileLock(self._path(".client-binding.lock"), timeout=30):
            self.owner.check()
            binding = self._path(".client-binding.json")
            if not forget and not binding.exists():
                previous = _read(self._path(".client.json")) or {}
                issuer = (self.stored() or {}).get("hermes_issuer")
                if previous.get("client_id") and issuer:
                    _write(binding, {"client_id": previous["client_id"], "evidence": issuer})
            for suffix in (".json", ".client.json", ".meta.json"):
                self._path(suffix).unlink(missing_ok=True)
            if forget:
                binding.unlink(missing_ok=True)

    def bind(self, options: Mapping[str, Any], meta: Mapping[str, Any]) -> None:
        """A configured client remains tied to its issuer across logout and reauthorization."""
        self.owner.check()
        client_id = options.get("client_id")
        if not client_id:
            return
        issuer = str(meta.get("issuer") or "").rstrip("/")
        if not issuer:
            raise ValueError("Cannot verify the authorization server for this OAuth client.")
        binding = self._path(".client-binding.json")
        binding.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with FileLock(self._path(".client-binding.lock"), timeout=30):
            self.owner.check()
            saved = _read(binding)
            if saved is None and binding.exists():
                raise ValueError("Cannot read the configured OAuth client binding.")
            previous = _read(self._path(".client.json")) or {}
            known = ""
            if saved and saved.get("client_id") == client_id:
                known = str(saved.get("issuer") or saved.get("evidence") or "")
            elif previous.get("client_id") == client_id:
                known = str((self.stored() or {}).get("hermes_issuer") or "")
            if known and known.rstrip("/") != issuer:
                raise ValueError("The configured OAuth client belongs to another authorization server.")
            _write(binding, {"client_id": client_id, "issuer": issuer})

    def complete(self, client: dict[str, Any], meta: dict[str, Any], fresh: dict[str, Any]) -> None:
        """Publish only an approved grant, keeping a failed or cancelled attempt out of token files."""
        self.owner.check()
        token_dir(self.home).mkdir(parents=True, exist_ok=True, mode=0o700)
        with FileLock(self._path(".client-binding.lock"), timeout=30):
            self.owner.check()
            _write(self._path(".client.json"), client)
            _write(self._path(".meta.json"), meta)
            self.save(fresh, issuer=meta.get("issuer"))


def _post_form(url: str, fields: dict[str, str], client: dict[str, Any], *,
               timeout: float = 30, token: bool = True) -> dict[str, Any]:
    import base64
    import urllib.request

    headers = {"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"}
    body = dict(fields)
    method = client.get("token_endpoint_auth_method") or ("client_secret_post" if client.get("client_secret")
                                                           else "none")
    if method == "client_secret_basic" and client.get("client_secret"):
        pair = f"{urllib.parse.quote(client['client_id'])}:{urllib.parse.quote(client['client_secret'])}"
        headers["Authorization"] = "Basic " + base64.b64encode(pair.encode()).decode()
    else:
        body["client_id"] = str(client["client_id"])
        if method == "client_secret_post" and client.get("client_secret"):
            body["client_secret"] = str(client["client_secret"])
    request = urllib.request.Request(url, data=urllib.parse.urlencode(body).encode(), headers=headers, method="POST")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        data = json.loads(response.read().decode("utf-8"))
    if not isinstance(data, dict) or (token and not data.get("access_token")):
        raise ValueError("the token endpoint answered without an access_token")
    return data
=======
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

    async def set_tokens(self, tokens: OAuthToken) -> None:
        previous = self.tokens.stored() or {}
        self.tokens.save(tokens.model_dump(mode="json", exclude_none=True),
                         issuer=self.issuer or previous.get("hermes_issuer"))

    async def get_client_info(self) -> OAuthClientInformationFull | None:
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
>>>>>>> rw-tools

    async def set_client_info(self, client_info: OAuthClientInformationFull) -> None:
        self.tokens.save_client(client_info.model_dump(mode="json", exclude_none=True))


def _metadata(tokens: Tokens) -> OAuthMetadata | None:
    """`.meta.json` as the SDK's `OAuthMetadata`. An old file may hold only `token_endpoint`: the
    required fields it lacks are named after the token endpoint's origin."""
    meta = tokens.meta() or {}
    endpoint = meta.get("token_endpoint")
    if not endpoint:
        return None
<<<<<<< HEAD
    return data if isinstance(data, dict) else None


def discover(server_url: str, owner: ProfileOwner) -> dict[str, Any] | None:
    """The authorization server metadata for an MCP server: its protected-resource document names
    the authorization server; without one, the server's own origin is tried."""
    def read(url: str) -> dict[str, Any] | None:
        return None if owner.problem() else _get_json(url)

    parts = urllib.parse.urlsplit(server_url)
    origin = f"{parts.scheme}://{parts.netloc}"
    issuer = origin
    resource = read(f"{origin}/.well-known/oauth-protected-resource{parts.path.rstrip('/')}") or \
        read(f"{origin}/.well-known/oauth-protected-resource")
    servers = resource.get("authorization_servers") if resource else None
    if isinstance(servers, list) and servers:
        issuer = str(servers[0]).rstrip("/")
    issuer_parts = urllib.parse.urlsplit(issuer)
    base, path = f"{issuer_parts.scheme}://{issuer_parts.netloc}", issuer_parts.path.rstrip("/")
    for candidate in (f"{base}/.well-known/oauth-authorization-server{path}",
                      f"{base}/.well-known/openid-configuration{path}", f"{issuer}/.well-known/openid-configuration"):
        if (meta := read(candidate)) and meta.get("token_endpoint"):
            if str(meta.get("issuer") or issuer).rstrip("/") != issuer:
                continue
            meta.setdefault("issuer", issuer)
            return meta
    return None


# --- signing in from nothing ----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Started:
    """Open `url`; `done` means the token exchange finished or failed. `error` says why."""

    url: str
    done: threading.Event
    error: list[str]


def _register(meta: dict[str, Any], redirect: str, options: Mapping[str, Any]) -> dict[str, Any]:
    if options.get("client_id"):
        return {"client_id": str(options["client_id"]),
                **{k: options[k] for k in ("client_secret", "token_endpoint_auth_method") if options.get(k)}}
    endpoint = meta.get("registration_endpoint")
    if not endpoint:
        raise ValueError("the authorization server offers no client registration; set mcp_servers.<name>.oauth."
                         "client_id")
    import urllib.request

    body = {"client_name": str(options.get("client_name") or "Hermes Agent"), "redirect_uris": [redirect],
            "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
            "token_endpoint_auth_method": str(options.get("token_endpoint_auth_method") or "none")}
    request = urllib.request.Request(str(endpoint), data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json", "Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=30) as response:
        client = json.loads(response.read().decode("utf-8"))
    if not isinstance(client, dict) or not client.get("client_id"):
        raise ValueError("client registration answered without a client_id")
    return client


def authorize(home: Path, server: str, url: str, options: Any = None, *, wait: float = 600.0) -> Started:
    """Start the browser sign-in (PKCE, a loopback redirect, dynamic client registration when no
    `oauth.client_id` is configured). The tokens are written when the browser comes back."""
    import base64
    import hashlib
    import secrets
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    options = options if isinstance(options, Mapping) else {}
    if not url:
        raise ValueError(f"MCP server '{server}' has no url; only remote servers sign in with OAuth")
    tokens = Tokens(home, server, url)
    tokens.owner.check()
    meta = discover(url, tokens.owner)
    tokens.owner.check()
    if not meta or not meta.get("authorization_endpoint"):
        raise ValueError(f"MCP server '{server}' publishes no OAuth authorization server metadata")
    arrived, done = threading.Event(), threading.Event()
    error: list[str] = []
    verifier, state = secrets.token_urlsafe(48), secrets.token_urlsafe(16)
    host = str(options.get("redirect_host") or "127.0.0.1")
    got: dict[str, str] = {}

    class Callback(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_GET(self) -> None:
            query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(self.path).query))
            ok = query.get("state") == state and "code" in query
            self.send_response(200 if ok else 400)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"Signed in; you can close this tab." if ok else b"Sign-in failed.")
            if not arrived.is_set() and query.get("state") == state and (ok or "error" in query):
                got.update(query)
                arrived.set()

    httpd = ThreadingHTTPServer((host, int(options.get("redirect_port") or 0)), Callback)
    redirect = str(options.get("redirect_uri") or f"http://{host}:{httpd.server_address[1]}/callback")
    try:
        tokens.bind(options, meta)
        client = _register(meta, redirect, options)
        tokens.owner.check()
    except Exception:
        httpd.server_close()
        raise
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    params = {"response_type": "code", "client_id": client["client_id"], "redirect_uri": redirect,
              "code_challenge": challenge, "code_challenge_method": "S256", "state": state, "resource": url}
    if options.get("scope"):
        params["scope"] = str(options["scope"])
    link = f"{meta['authorization_endpoint']}?{urllib.parse.urlencode(params)}"

    def finish() -> None:
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        try:
            if not arrived.wait(wait) or "code" not in got:
                error.append(got.get("error_description") or got.get("error") or "the sign-in was not completed")
                return
            grant = {"grant_type": "authorization_code", "code": got["code"], "redirect_uri": redirect,
                     "code_verifier": verifier}
            tokens.owner.check()
            fresh = _post_form(str(meta["token_endpoint"]), grant, client)
            tokens.complete(client, meta, fresh)
        except Exception as exc:
            error.append(str(exc) or type(exc).__name__)
        finally:
            done.set()
            httpd.shutdown()
            httpd.server_close()

    threading.Thread(target=finish, daemon=True, name=f"mcp-oauth-{server}").start()
    return Started(link, done, error)


def _seconds(value: object) -> float:
    try:
        seconds = float(str(value))
    except ValueError:
        seconds = 0
    if seconds <= 0 or not math.isfinite(seconds):
        raise ValueError("Invalid OAuth device authorization lifetime or interval")
    return seconds


def _poll_error(response: urllib.error.HTTPError) -> str:
    with response:
        try:
            body = json.loads(response.read())
        except ValueError:
            body = {}
    return str(body.get("error", "")) if isinstance(body, dict) else ""


def authorize_device(home: Path, server: str, url: str, options: Mapping[str, Any],
                     display: Callable[[str, str], None]) -> None:
    """RFC 8628. Keep the prior grant until the user has approved the replacement."""
    tokens = Tokens(home, server, url)
    tokens.owner.check()
    meta = discover(url, tokens.owner)
    tokens.owner.check()
    if not meta or not meta.get("device_authorization_endpoint"):
        raise ValueError(f"MCP server '{server}' has no device authorization endpoint")
    tokens.bind(options, meta)
    redirect = str(options.get("redirect_uri") or "http://127.0.0.1:8420/callback")
    client = _register(meta, redirect, options)
    fields = {"resource": url}
    if options.get("scope"):
        fields["scope"] = str(options["scope"])
    tokens.owner.check()
    result = _post_form(str(meta["device_authorization_endpoint"]), fields, client, token=False)
    link = result.get("verification_uri_complete") or result.get("verification_uri")
    code, device = result.get("user_code"), result.get("device_code")
    if (not isinstance(link, str) or urllib.parse.urlsplit(link).scheme not in ("http", "https")
            or not code or not device):
        raise ValueError("Device authorization response has invalid fields")
    interval = _seconds(result.get("interval", 5))
    deadline = time.monotonic() + _seconds(result.get("expires_in"))
    tokens.owner.check()
    display(link, str(code))
    grant = {"grant_type": "urn:ietf:params:oauth:grant-type:device_code", "device_code": str(device),
             "resource": url}
    while time.monotonic() + interval < deadline:
        time.sleep(interval)
        tokens.owner.check()
        try:
            fresh = _post_form(str(meta["token_endpoint"]), grant, client,
                               timeout=max(0.01, deadline - time.monotonic()))
        except urllib.error.HTTPError as failure:
            reason = _poll_error(failure)
            if reason == "authorization_pending":
                continue
            if reason == "slow_down":
                interval += 5
                continue
            label = reason if reason in ("access_denied", "expired_token") else f"HTTP {failure.code}"
            raise ValueError(f"Device authorization failed: {label}") from None
        except TimeoutError:
            interval *= 2
            continue
        if not fresh.get("scope") and options.get("scope"):
            fresh["scope"] = options["scope"]
        tokens.complete(client, meta, fresh)
        return
    raise ValueError("Device authorization expired before approval; run login again")
=======
    parts = urlsplit(str(endpoint))
    origin = f"{parts.scheme}://{parts.netloc}"
    issuer = meta.get("issuer") or (tokens.stored() or {}).get("hermes_issuer") or origin
    try:
        return OAuthMetadata.model_validate({"authorization_endpoint": f"{origin}/authorize", **meta,
                                             "issuer": issuer})
    except ValueError:
        return None


class Provider(OAuthClientProvider):
    """The SDK's provider with this tree's files, refresh lock and (for hubs) no browser."""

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

    async def _handle_token_response(self, response: httpx2.Response) -> None:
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



def provider(tokens: Tokens, options: Mapping[str, Any], *, redirect: str = PLACEHOLDER_REDIRECT,
             redirect_handler: Any = None, callback_handler: Any = None) -> Provider:
    """An httpx2 `Auth` for one server. Without handlers it is a hub's: refresh only, never a browser."""
    metadata = OAuthClientMetadata.model_validate({
        "client_name": str(options.get("client_name") or "Hermes Agent"), "redirect_uris": [redirect],
        "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
        "token_endpoint_auth_method": str(options.get("token_endpoint_auth_method") or "none"),
        **({"scope": str(options["scope"])} if options.get("scope") else {})})
    made = Provider(tokens.url, metadata, Storage(tokens, options), redirect_handler=redirect_handler,
                             callback_handler=callback_handler)
    made.tokens, made.interactive = tokens, redirect_handler is not None
    return made


>>>>>>> rw-tools
