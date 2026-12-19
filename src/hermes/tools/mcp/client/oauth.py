"""OAuth tokens for `auth: oauth` servers, in the files `hermes mcp login` writes.

`HERMES_HOME/mcp-tokens/<name>.json` holds the token (`access_token`, `token_type`,
`refresh_token`, `expires_in`, `scope`, plus `expires_at`, an absolute epoch, and `hermes_issuer`);
`<name>.client.json` the registered client (`client_id`, `client_secret`,
`token_endpoint_auth_method`); `<name>.meta.json` the authorization server's metadata
(`token_endpoint`). Files are 0600 in a 0700 directory.

`Tokens.bearer()` answers the access token, refreshing it first when it expires within a minute;
`Tokens.refresh()` spends the refresh token once (after a 401). A refresh holds
`<name>.json.refresh.lock`, re-reads the file under it, and skips the POST when another process
already refreshed. Signing in from nothing (discovery, client registration, the browser) is
`authorize()`.
"""

import contextlib
import json
import logging
import math
import re
import threading
import time
import urllib.error
import urllib.parse
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from hermes.core.fs import FileLock, write_secret
from hermes.core.profiles.ownership import ProfileOwner

logger = logging.getLogger(__name__)

SKEW = 60.0
CANCELLED = "OAuth cancelled by user"  # main's mcp_oauth_sessions.cancel_flow message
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


def _write(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with contextlib.suppress(OSError):
        path.parent.chmod(0o700)
    write_secret(path, json.dumps(data, indent=2).encode())


class Tokens:
    def __init__(self, home: Path, server: str, url: str = "") -> None:
        self.home, self.server, self.url = home, server, url
        self.owner = ProfileOwner.bind(home)

    def _path(self, suffix: str) -> Path:
        return token_dir(self.home) / f"{safe_name(self.server)}{suffix}"

    def stored(self) -> dict[str, Any] | None:
        return None if self.owner.problem() else _read(self._path(".json"))

    def present(self) -> bool:
        token = self.stored()
        return bool(token and token.get("access_token"))

    def bearer(self) -> str | None:
        token = self.stored()
        if not token or not token.get("access_token"):
            return None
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


def _get_json(url: str) -> dict[str, Any] | None:
    import urllib.request

    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"Accept": "application/json"}),
                                    timeout=15) as response:
            data = json.loads(response.read().decode("utf-8"))
    except Exception:
        return None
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
    """Open `url`; `done` means the token exchange finished or failed. `error` says why. `cancel` ends a sign-in
    still waiting for the browser: the callback listener closes and `error` says it was cancelled."""

    url: str
    done: threading.Event
    error: list[str]
    cancel: Callable[[], None]
    deliver: Callable[[Mapping[str, str]], str]
    """Hand in the browser's redirect query when the client caught it (`relay`): "" when taken, else why not (a
    state mismatch, or a second answer)."""


def relay_redirect(uri: str) -> str:
    """A client-side redirect must be plain-http loopback with a port (RFC 8252; main's
    _validate_client_redirect_uri); answers its normal form, or raises ValueError."""
    parts = urllib.parse.urlsplit(str(uri or "").strip())
    host = (parts.hostname or "").lower()
    try:
        port = parts.port
    except ValueError:
        port = None
    if (parts.scheme != "http" or host not in ("127.0.0.1", "localhost", "::1") or not port
            or parts.username is not None or parts.password is not None):
        raise ValueError("client_redirect_uri must be a loopback http URL like http://127.0.0.1:<port>/callback")
    return f"http://{'[' + host + ']' if ':' in host else host}:{port}{parts.path or '/callback'}"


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


def authorize(home: Path, server: str, url: str, options: Any = None, *, wait: float = 600.0,
              relay: str = "") -> Started:
    """Start the browser sign-in (PKCE, a loopback redirect, dynamic client registration when no
    `oauth.client_id` is configured). The tokens are written when the browser comes back. With `relay` (a
    loopback redirect on the CLIENT's machine, for a backend the browser cannot reach: main's
    client_redirect_uri) no listener is bound here; the client hands the redirect in through `deliver`."""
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
    taken = threading.Lock()  # the browser's answer and a cancel: whichever comes first is the outcome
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
            accept(query)

    def accept(query: Mapping[str, str]) -> str:
        """The browser's answer, once: the state must match and it must carry a code or an error."""
        with taken:
            if arrived.is_set():
                return "OAuth callback already received"
            if not secrets.compare_digest(str(query.get("state") or ""), state):
                return "OAuth callback state mismatch"
            if "code" not in query and "error" not in query:
                return "OAuth callback did not include code or error"
            got.update(query)
            arrived.set()
            return ""

    httpd = None if relay else ThreadingHTTPServer((host, int(options.get("redirect_port") or 0)), Callback)
    redirect = relay_redirect(relay) if relay else str(
        options.get("redirect_uri") or f"http://{host}:{httpd.server_address[1] if httpd else 0}/callback")
    try:
        tokens.bind(options, meta)
        client = _register(meta, redirect, options)
        tokens.owner.check()
    except Exception:
        if httpd is not None:
            httpd.server_close()
        raise
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    params = {"response_type": "code", "client_id": client["client_id"], "redirect_uri": redirect,
              "code_challenge": challenge, "code_challenge_method": "S256", "state": state, "resource": url}
    if options.get("scope"):
        params["scope"] = str(options["scope"])
    link = f"{meta['authorization_endpoint']}?{urllib.parse.urlencode(params)}"

    def finish() -> None:
        if httpd is not None:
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
            if httpd is not None:
                httpd.shutdown()  # closed before `done`: a caller that saw the outcome finds nobody listening
                httpd.server_close()
            done.set()

    def cancel() -> None:
        with taken:
            if arrived.is_set():
                return
            got["error_description"] = CANCELLED
            arrived.set()

    threading.Thread(target=finish, daemon=True, name=f"mcp-oauth-{server}").start()
    return Started(link, done, error, cancel, accept)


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
