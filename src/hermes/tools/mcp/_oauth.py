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
from __future__ import annotations

import contextlib
import json
import logging
import re
import time
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from hermes.core.fs import FileLock, write_secret

logger = logging.getLogger(__name__)

SKEW = 60.0
_SAFE = re.compile(r"[^\w\-]")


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


def _write(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with contextlib.suppress(OSError):
        path.parent.chmod(0o700)
    write_secret(path, json.dumps(data, indent=2).encode())


@dataclass(frozen=True, slots=True)
class Tokens:
    home: Path
    server: str
    url: str = ""

    def _path(self, suffix: str) -> Path:
        return token_dir(self.home) / f"{safe_name(self.server)}{suffix}"

    def stored(self) -> dict[str, Any] | None:
        return _read(self._path(".json"))

    def present(self) -> bool:
        token = self.stored()
        return bool(token and token.get("access_token"))

    def bearer(self) -> str | None:
        token = self.stored()
        if not token or not token.get("access_token"):
            return None
        expires = token.get("expires_at")
        due = isinstance(expires, (int, float)) and expires - SKEW < time.time() and token.get("refresh_token")
        if due and self.refresh(stale=str(token["access_token"])):
            token = self.stored() or token
        return str(token.get("access_token") or "") or None

    def refresh(self, *, stale: str | None = None) -> bool:
        """Spend the refresh token once. True when a new access token is on disk."""
        path = self._path(".json")
        with FileLock(self._path(".json.refresh.lock"), timeout=30):
            token = _read(path) or {}
            if stale is not None and token.get("access_token") not in (None, stale):
                return True                                  # another process refreshed meanwhile
            if not token.get("refresh_token"):
                return False
            endpoint, client = self._token_endpoint(), _read(self._path(".client.json")) or {}
            if not endpoint or not client.get("client_id"):
                return False
            try:
                fresh = _post_form(endpoint, {"grant_type": "refresh_token", "refresh_token": token["refresh_token"]},
                                   client)
            except Exception as exc:
                logger.warning("MCP OAuth '%s': token refresh failed: %s", self.server, exc)
                return False
            self.save({**{k: v for k, v in token.items() if k == "refresh_token"}, **fresh},
                      issuer=token.get("hermes_issuer"))
            return True

    def save(self, token: dict[str, Any], *, issuer: Any = None) -> None:
        data = {k: v for k, v in token.items() if v is not None}
        if isinstance(data.get("expires_in"), (int, float)):
            data["expires_at"] = time.time() + float(data["expires_in"])
        if issuer:
            data["hermes_issuer"] = issuer
        _write(self._path(".json"), data)

    def clear(self) -> None:
        for suffix in (".json", ".client.json", ".meta.json"):
            self._path(suffix).unlink(missing_ok=True)

    def _token_endpoint(self) -> str | None:
        meta = _read(self._path(".meta.json")) or {}
        if meta.get("token_endpoint"):
            return str(meta["token_endpoint"])
        if not self.url:
            return None
        found = discover(self.url)
        if found:
            _write(self._path(".meta.json"), found)
        return str(found.get("token_endpoint") or "") or None if found else None


def _post_form(url: str, fields: dict[str, str], client: dict[str, Any]) -> dict[str, Any]:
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
    with urllib.request.urlopen(request, timeout=30) as response:
        data = json.loads(response.read().decode("utf-8"))
    if not isinstance(data, dict) or not data.get("access_token"):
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


def discover(server_url: str) -> dict[str, Any] | None:
    """The authorization server metadata for an MCP server: its protected-resource document names
    the authorization server; without one, the server's own origin is tried."""
    parts = urllib.parse.urlsplit(server_url)
    origin = f"{parts.scheme}://{parts.netloc}"
    issuer = origin
    resource = _get_json(f"{origin}/.well-known/oauth-protected-resource{parts.path.rstrip('/')}") or \
        _get_json(f"{origin}/.well-known/oauth-protected-resource")
    servers = resource.get("authorization_servers") if resource else None
    if isinstance(servers, list) and servers:
        issuer = str(servers[0]).rstrip("/")
    issuer_parts = urllib.parse.urlsplit(issuer)
    base, path = f"{issuer_parts.scheme}://{issuer_parts.netloc}", issuer_parts.path.rstrip("/")
    for candidate in (f"{base}/.well-known/oauth-authorization-server{path}",
                      f"{base}/.well-known/openid-configuration{path}", f"{issuer}/.well-known/openid-configuration"):
        if (meta := _get_json(candidate)) and meta.get("token_endpoint"):
            return meta
    return None
