"""The `mcp` SDK's OAuth over this tree's token files (`client.tokens`): `Storage`, the SDK's `TokenStorage`,
and `provider()`, its `OAuthClientProvider`.

The provider refreshes a token that expires within a minute before sending, holding
`<name>.json.refresh.lock` across the refresh and re-reading the files under it, so two processes never
spend one refresh token twice. A hub's provider never opens a browser: a 401 spends the refresh token
once more, then raises `SignInNeeded` (the connection parks until the user signs in).
"""

import logging
import time
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

import anyio
import httpx2
from mcp.client.auth import OAuthClientProvider
from mcp.shared.auth import OAuthClientInformationFull, OAuthClientMetadata, OAuthMetadata, OAuthToken

from hermes.core.json import as_str
from hermes.tools.mcp.client.tokens import SKEW, SignInNeeded, Tokens

logger = logging.getLogger(__name__)

PLACEHOLDER_REDIRECT = "http://127.0.0.1/callback"


class Storage:
    """The SDK's `TokenStorage` over `Tokens`: `expires_at` on disk becomes the seconds left on read, and
    `hermes_issuer` is kept beside the token without reaching the SDK."""

    def __init__(self, tokens: Tokens, options: Mapping[str, Any]) -> None:
        self.tokens, self.options = tokens, options
        self.issuer: str | None = None

    async def get_tokens(self) -> OAuthToken | None:
        data = self.tokens.stored()
        if not data or not data.get("access_token"):
            return None
        self.issuer = self.issuer or as_str(data.get("hermes_issuer"))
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

    async def set_client_info(self, client_info: OAuthClientInformationFull) -> None:
        self.tokens.save_client(client_info.model_dump(mode="json", exclude_none=True))


def _metadata(tokens: Tokens) -> OAuthMetadata | None:
    """`.meta.json` as the SDK's `OAuthMetadata`. An old file may hold only `token_endpoint`: the
    required fields it lacks are named after the token endpoint's origin."""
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


