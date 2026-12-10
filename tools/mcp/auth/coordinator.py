"""MCP OAuth provider customizations and per-server OAuth coordinator."""

from __future__ import annotations

import asyncio
import contextvars
import hashlib
import json
import logging
import re
import threading
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit

from tools.mcp.auth import flows as _auth_flows
from tools.mcp.auth import storage as _auth_storage
from tools.mcp.auth.flows import OAuthNonInteractiveError, _is_interactive, force_interactive_oauth
from tools.mcp.auth.storage import HermesTokenStorage, _get_token_dir, _safe_filename, remove_oauth_tokens

logger = logging.getLogger(__name__)


# Authorization servers that advertise ``authorization_response_iss_parameter_supported`` and then
# omit ``iss`` from the redirect (#111135). Exact issuer match, nothing else is relaxed.
_ISS_OMITTING_ISSUERS = frozenset({"https://api.figma.com"})

# Path-scoped issuers whose redirect ``iss`` is their bare origin (monday.com, #96107). Exact issuer
# match; every other path issuer keeps the SDK's strict RFC 9207 comparison.
_ORIGIN_ISS_ISSUERS = frozenset({"https://auth.monday.com/mcp"})

# Authorization-server metadata documents the SDK tries in its 401 branch (RFC 8414 / OIDC discovery).
_ASM_DISCOVERY_PATHS = ("/.well-known/oauth-authorization-server", "/.well-known/openid-configuration")
_DISCOVERY_CONTEXT_LEAD = "Could not read authorization-server metadata"
# A set-aside grant is re-checked this long before its access token expires: the check runs before the
# request waits for the context lock, and the token may expire while it waits.
_SET_ASIDE_RECHECK_MARGIN_SECONDS = 60.0

# A concrete Entra tenant endpoint as it appears in an RFC 9207 ``iss``: same front door and ``/v2.0``
# path shape as the ``{tenantid}`` template, with the tenant spelled out (a GUID on the tenant-specific
# endpoint, or the encoded placeholder itself).
_ENTRA_TENANT_ENDPOINT_RE = re.compile(r"^https://login\.microsoftonline\.com/[^/]+/v2\.0/?$")

_authorization_requested = contextvars.ContextVar("_mcp_oauth_authorization_requested", default=False)


@contextmanager
def request_authorization() -> Generator[None, None, None]:
    """Authorize even when the server never challenges: Google's hosted Gmail/Calendar/Drive MCP servers
    answer ``initialize`` and ``tools/list`` anonymously and only want a token for ``tools/call``, so the
    login probe never saw the 401 that starts the SDK flow and ended with no token (#89412, #137289).

    Inside this block the first anonymous 2xx resource response is handed to the SDK as a bare 401, so
    the full SDK flow (PRM/ASM discovery, issuer checks, registration, consent, token exchange) runs
    unchanged. A ContextVar, like ``force_interactive_oauth``, so it reaches the MCP event-loop thread;
    background connects never set it."""
    token = _authorization_requested.set(True)
    try:
        yield
    finally:
        _authorization_requested.reset(token)


@contextmanager
def interactive_login() -> Generator[None, None, None]:
    """The login mode of every interactive MCP sign-in: ``hermes mcp login``, the dashboard's
    ``/api/mcp/{name}/oauth/start`` worker and the Desktop/TUI gateway's ``mcp.oauth.*`` sessions.
    The user is present (no TTY needed) and the sign-in starts even on a server that never
    challenges; one seam, so no surface can drift back to waiting for a 401 (#89412)."""
    with force_interactive_oauth(), request_authorization():
        yield


def _default_auth_request_user_agent() -> str:
    """``Hermes-Agent/<version>`` for SDK-built OAuth requests that would otherwise carry no User-Agent at
    all; versioned so an operator debugging a WAF block can tell which client they are looking at."""
    from hermes_cli.version_info import get_version_info
    return f"Hermes-Agent/{get_version_info().base_version}"


DEFAULT_AUTH_REQUEST_USER_AGENT = _default_auth_request_user_agent()


def stamp_default_user_agent(request):
    """Give an SDK-built OAuth request (discovery, registration, token) a User-Agent if it has none.

    The SDK builds those as bare ``httpx.Request`` objects and sends them through ``client.send()``,
    which never merges the client's default headers, so they leave with NO ``User-Agent`` at all.
    WAF-fronted authorization servers (www.tradingview.com, coda.io) answer 403 to header-less
    requests while curl and a plain ``client.get()`` get 200 — the metadata document is then "not
    found", the SDK falls back to guessing ``/register`` and ``/authorize`` on the MCP host, and the
    user sees ``Registration failed: 404`` (#113771). Only an absent header is filled, so a
    configured ``oauth.user_agent`` (token requests) still wins."""
    if "user-agent" not in request.headers:
        request.headers["User-Agent"] = DEFAULT_AUTH_REQUEST_USER_AGENT
    return request


def _asm_discovery_failure(response) -> str | None:
    """``"<status> from <url>"`` when *response* is a failed authorization-server metadata fetch."""
    req = getattr(response, "request", None)
    status = getattr(response, "status_code", None)
    if req is None or status is None or 200 <= status < 300:
        return None
    url = str(req.url)
    return f"{status} from {url}" if any(p in url for p in _ASM_DISCOVERY_PATHS) else None


def _with_discovery_context(exc: Exception, failures: list[str]):
    """Re-shape a registration error raised after every metadata fetch failed: lead with the discovery
    failure, since the 404 on the guessed ``/register`` URL is only its consequence (#113771)."""
    return type(exc)(f"{_DISCOVERY_CONTEXT_LEAD} ({'; '.join(failures)}); dynamic client registration "
                     f"then fell back to a guessed endpoint on the MCP host and failed: {exc}")


class _RefreshCompletedByPeer(Exception):
    """Restart the SDK auth flow: a peer rotated the grant we were about to present."""

def _metadata_issuer(context: Any) -> str | None:
    """Discovered authorization-server issuer from the SDK auth context, without trailing slash."""
    meta = getattr(context, "oauth_metadata", None)
    issuer = getattr(meta, "issuer", None) if meta is not None else None
    return (str(issuer).rstrip("/") or None) if issuer else None


def metadata_issued_by_origin(metadata: Any, auth_server_url: str | None, response: Any) -> bool:
    """Whether *metadata* may stand in for the exact-issuer match of RFC 8414 §3.3 because it is the
    document of the path-scoped authorization server *auth_server_url* and names that server's origin.

    The issuer check stops a party controlling a path or a sibling host from making the client accept
    endpoints of a different authorization server (RFC 8414 §3.3, RFC 9728 §3.3). This narrow shape keeps
    that boundary: *response* must be the document fetched directly (no redirect) from the RFC 8414 §3.1
    well-known URL DERIVED from the advertised identifier, ``<origin>/.well-known/oauth-authorization-server
    <path>`` — a location only the origin's operator controls — and its ``issuer`` must be exactly that
    origin, i.e. the advertised server is ``issuer + path``. ``response.url`` is the URL the body was
    actually read from (the final request after any followed redirect), so a redirected document never
    matches. Whoever can publish that document already
    controls the origin's well-known tree, so accepting it grants a path-controlling attacker nothing.
    Strava's MCP connector publishes exactly this pair (#116233). Anything else (another origin, a
    different path, the root or OIDC fallback documents, a redirect target) still goes through the
    exact-string check."""
    from urllib.parse import urlsplit
    if not auth_server_url:
        return False
    parts = urlsplit(auth_server_url)
    path = parts.path.rstrip("/")
    if (not path or ".." in path.split("/") or parts.username is not None or parts.query or parts.fragment
            or response.status_code != 200):
        return False
    origin = f"{parts.scheme}://{parts.netloc}"
    derived = f"{origin}/.well-known/oauth-authorization-server{path}"
    return str(response.url) == derived and str(metadata.issuer).rstrip("/") == origin


_ENTRA_MULTI_TENANT_SERVERS = frozenset({
    "https://login.microsoftonline.com/common/v2.0",
    "https://login.microsoftonline.com/organizations/v2.0",
})
_ENTRA_TENANT_TEMPLATE_ISSUER = "https://login.microsoftonline.com/{tenantid}/v2.0"


def entra_issuer_template_matches(metadata: Any, auth_server_url: str | None) -> bool:
    """Whether *metadata* is the document of a known Entra multi-tenant endpoint whose ``issuer``
    is the documented ``{tenantid}`` template instead of a concrete identifier.

    Entra's ``/common`` and ``/organizations`` endpoints return
    ``https://login.microsoftonline.com/{tenantid}/v2.0`` as the issuer of their OIDC metadata — the
    placeholder is only substituted on the tenant-specific endpoint — so the exact-string comparison
    of RFC 8414 §3.3 rejects Microsoft-hosted MCP servers (Sentinel, #132730) that advertise one of
    these authorization servers. The boundary stays as narrow as the document's own claim: the
    advertised server must be exactly one of the two Entra multi-tenant endpoints, and the issuer
    must be exactly the template on that same host — ``str(AnyHttpUrl)`` percent-encodes the braces
    (``%7Btenantid%7D``), so the comparison decodes one level and accepts both spellings. A
    different host, port, path or placeholder still fails the exact-string check, and whoever can
    publish the document on ``login.microsoftonline.com`` already controls that origin."""
    if not auth_server_url or str(auth_server_url).rstrip("/") not in _ENTRA_MULTI_TENANT_SERVERS:
        return False
    issued = unquote(str(getattr(metadata, "issuer", "") or ""))
    return issued.rstrip("/") == _ENTRA_TENANT_TEMPLATE_ISSUER


def _join_authorization_endpoint_query(
    authorization_endpoint: str,
    authorization_url: str,
) -> str:
    """Join SDK-generated OAuth parameters onto a discovered endpoint.

    MCP SDK 2.0 appends ``?`` unconditionally. Preserve the endpoint's raw
    query and fragment while moving generated parameters into the query. An
    identical RFC 8707 ``resource`` already supplied by the endpoint wins;
    distinct resource values remain repeated as the RFC permits.
    """
    generated_prefix = f"{authorization_endpoint}?"
    if not authorization_url.startswith(generated_prefix):
        return authorization_url

    generated_query = authorization_url[len(generated_prefix):]
    endpoint = urlsplit(authorization_endpoint)
    existing_resources = {
        value
        for key, value in parse_qsl(endpoint.query, keep_blank_values=True)
        if key == "resource"
    }
    generated_params = [
        (key, value)
        for key, value in parse_qsl(generated_query, keep_blank_values=True)
        if key != "resource" or value not in existing_resources
    ]
    encoded_generated = urlencode(generated_params)
    replaced = {key for key, _ in generated_params if key != "resource"}
    merged_query = "&".join(segment for segment in endpoint.query.split("&")
                            if segment and unquote(segment.split("=", 1)[0].replace("+", " ")) not in replaced)
    if merged_query and encoded_generated:
        merged_query += "&"
    merged_query += encoded_generated
    return urlunsplit(
        (endpoint.scheme, endpoint.netloc, endpoint.path, merged_query, endpoint.fragment)
    )


async def _perform_authorization_code_grant_with_compatible_query(
    provider: Any,
    parent_method: Any,
):
    """Run the SDK grant while repairing its authorization URL."""
    original_redirect_handler = provider.context.redirect_handler
    metadata = provider.context.oauth_metadata
    authorization_endpoint = (
        str(metadata.authorization_endpoint)
        if metadata is not None and metadata.authorization_endpoint
        else None
    )
    if original_redirect_handler is None or authorization_endpoint is None:
        return await parent_method()

    async def redirect_handler(authorization_url: str) -> None:
        await original_redirect_handler(
            _join_authorization_endpoint_query(
                authorization_endpoint,
                authorization_url,
            )
        )

    provider.context.redirect_handler = redirect_handler
    try:
        return await parent_method()
    finally:
        if provider.context.redirect_handler is redirect_handler:
            provider.context.redirect_handler = original_redirect_handler


def redirect_iss_for_issuer(context: Any, iss: str | None) -> str | None:
    """The discovered issuer when redirect *iss* names it in a tolerated other shape, else None (the
    SDK's strict check then decides): the origin of a documented path-scoped issuer (monday.com, #96107), or a
    concrete Entra tenant endpoint for the ``{tenantid}`` template (#132730)."""
    meta = getattr(context, "oauth_metadata", None)
    issuer = str(getattr(meta, "issuer", "") or "")
    if not iss or not issuer or iss == issuer:
        return None
    if entra_issuer_template_matches(meta, str(getattr(context, "auth_server_url", "") or "")):
        return issuer if _ENTRA_TENANT_ENDPOINT_RE.match(str(iss)) else None
    parts = urlsplit(issuer)
    if issuer.rstrip("/") in _ORIGIN_ISS_ISSUERS and iss.rstrip("/") == f"{parts.scheme}://{parts.netloc}":
        return issuer
    return None


def google_offline_access_params(context: Any) -> dict[str, str]:
    """Parameters that ask the authorization server for a refresh token Google-style: Google issues
    one only when the authorization request carries ``access_type=offline`` — its idiom where OIDC
    servers use the ``offline_access`` scope that MCP discovery would advertise — so without the
    parameter the grant ends with the short-lived access token and every later reconnect (a gateway
    process, cron) fails back to an interactive login it cannot perform (#117510). Empty for every
    other issuer, whose requests keep the SDK-built parameters untouched."""
    from urllib.parse import urlsplit
    issuer = _metadata_issuer(context)
    if issuer is None or urlsplit(issuer).netloc != "accounts.google.com":
        return {}
    return {"access_type": "offline"}


def bind_issuer_from_context(context: Any) -> None:
    """Record the discovered issuer so the next ``storage.set_tokens`` (exchange or refresh) carries
    it. No-op when metadata is not discovered yet or storage is not Hermes'."""
    from tools.mcp.auth.storage import HermesTokenStorage
    storage = getattr(context, "storage", None)
    issuer = _metadata_issuer(context)
    if isinstance(storage, HermesTokenStorage) and issuer:
        storage.bind_issuer(issuer)


def _metadata_names_server(metadata: Any, advertised: str) -> bool:
    """Whether *metadata* is the advertised server's own document, in an issuer shape the sign-in flow
    accepts: the advertised issuer itself, its origin (``metadata_issued_by_origin``), or the Entra
    multi-tenant template. Another origin can claim none of these."""
    from mcp.client.auth.utils import issuers_match  # health: allow PLC0415 -- the MCP SDK is imported lazily across this module
    issuer, parts = str(getattr(metadata, "issuer", "") or ""), urlsplit(advertised)
    return (issuers_match(issuer, advertised) or issuer.rstrip("/") == f"{parts.scheme}://{parts.netloc}"
            or entra_issuer_template_matches(metadata, advertised))


def bind_configured_client(context: Any, client_id: str | None, issuer: str | None, *, secret: str | None) -> None:
    """Record that the configured ``oauth.client_id`` belongs to authorization server *issuer*, so its
    secret is never presented to another one (``_maybe_preregister_client``). *issuer* is the string the
    SDK compares stored credentials against (SEP-2352: the PRM-advertised server, or the resource origin
    on a server without PRM), taken right after a sign-in, never from a refresh: a refresh has no proof
    of which server the client belongs to. The live client record is stamped too: this process keeps
    using it until the next provider build.

    Callers bind only when the flow used the configured registration itself: a dynamic registration
    at another server can be handed the same client_id string. The live record must also carry the
    configured *secret*, so a registration that slipped past the caller's check still never binds."""
    storage, info = getattr(context, "storage", None), getattr(context, "client_info", None)
    if not (client_id and issuer and isinstance(storage, HermesTokenStorage) and info is not None
            and info.client_id == client_id and (info.client_secret or None) == (secret or None)):
        return
    storage.bind_configured_client(client_id, str(issuer))
    if info.issuer is None:
        context.client_info = info.model_copy(update={"issuer": storage.configured_client_issuer(client_id)})
        storage.write_configured_client_info(context.client_info)


def settle_configured_client_evidence(storage: Any, client_id: str | None, advertised: str | None) -> str | None:
    """Where a configured client signed in before bindings existed belongs, from the issuer its tokens
    recorded (``HermesTokenStorage.record_configured_client_evidence``): *advertised* when the recorded
    issuer names it in a shape the sign-in flow accepts (itself, its origin, the Entra template) or
    *advertised* is the bare origin of the host the evidence lives on (a device sign-in on a server without
    PRM accepts a path-scoped issuer there; that host serves both), else the recorded issuer itself, so the
    SDK registers a new client at the new server (also when nothing is advertised to compare with). Two
    path-scoped servers on one host are different servers. None without evidence."""
    recorded = (storage.configured_client_evidence(client_id)
                if isinstance(storage, HermesTokenStorage) and client_id else None)
    if not recorded:
        return None
    return advertised if advertised and _issuer_names_server(recorded, advertised) else recorded


def _issuer_names_server(issuer: str, advertised: str) -> bool:
    """Whether metadata issuer *issuer* belongs to the server the SDK knows as *advertised*: a shape the
    sign-in flow accepts (``_metadata_names_server``), or *advertised* is the bare origin of the host
    *issuer* lives on (a server without PRM may publish a path-scoped issuer; that host serves both)."""
    target = urlsplit(advertised)
    host_root = target.path in ("", "/") and urlsplit(issuer)[:2] == target[:2]
    return host_root or _metadata_names_server(SimpleNamespace(issuer=issuer), advertised)


def configured_secret_belongs_at(storage: HermesTokenStorage, client_id: str, issuer: str, *,
                                 label: tuple[bool, str | None] = (False, None)) -> bool:
    """Whether the configured client may authenticate at the authorization server whose metadata names
    *issuer*: the server it is bound to, else the one its pre-binding evidence names, else any (nothing
    ties it to a server yet). Every token request carrying the configured secret is checked against this,
    whatever client record or tokens it was built from.

    *label* says which server the metadata was fetched for: (True, the PRM-advertised server), (True, None)
    without PRM, (False, None) when that is unknown. A labelled document must come from the bound server
    itself: path-scoped servers on one host may all name that host as their issuer, so the issuer alone
    cannot tell them apart. An unknown one must name the bound server exactly; the shapes that need the
    server to resolve (origin-issued, the Entra template, a path issuer without PRM) fail closed."""
    from mcp.client.auth.utils import issuers_match  # health: allow PLC0415 -- the MCP SDK is imported lazily across this module
    bound = storage.configured_client_issuer(client_id)
    known, server = label
    if bound and server:
        return issuers_match(server, bound)
    if bound:
        return _issuer_names_server(issuer, bound) if known else issuers_match(issuer, bound)
    evidence = storage.configured_client_evidence(client_id)
    return not evidence or issuers_match(evidence, issuer) or _issuer_names_server(evidence, issuer)


def configured_client_owner_elsewhere(storage: HermesTokenStorage, client_id: str, issuer: str) -> str | None:
    """The authorization server the configured client belongs to when that is not *issuer*: its binding,
    else its pre-binding evidence settled against *issuer*. None when it may be used at *issuer*, or when
    nothing ties it to a server yet. Evidence that names another server stays evidence: it is not
    persisted as a binding, since only the server it names can settle it (a path-scoped issuer recorded
    on a server without PRM is that host's origin when the server returns there)."""
    from mcp.client.auth.utils import issuers_match  # health: allow PLC0415 -- the MCP SDK is imported lazily across this module
    owner = storage.configured_client_issuer(client_id) or settle_configured_client_evidence(storage, client_id, issuer)
    return owner if owner and not issuers_match(owner, issuer) else None


def enforce_refresh_token_issuer(context: Any) -> None:
    """Refuse to reuse a refresh token minted by a different issuer.

    The authorization server discovered for an MCP server can change (DNS takeover, protected-resource
    metadata edit, server migration); sending the stored refresh token to the new issuer hands it a
    long-lived credential. On mismatch the refresh token is stripped (memory + disk) while an unexpired
    access token stays usable; full re-authorization happens at expiry. Token files predating the field
    adopt the current issuer once rather than forcing a re-login. Runs after ``_initialize`` restored
    tokens + metadata, before the SDK's ``can_refresh_token()`` decision."""
    from tools.mcp.auth.storage import HermesTokenStorage
    storage = getattr(context, "storage", None)
    tokens = getattr(context, "current_tokens", None)
    if not isinstance(storage, HermesTokenStorage) or tokens is None or not getattr(tokens, "refresh_token", None):
        return
    current = _metadata_issuer(context)
    if current is None:
        return
    stored = (storage.loaded_issuer or "").rstrip("/") or None
    if stored is None:
        storage.stamp_issuer(current)
        return
    if stored != current:
        logger.warning("MCP OAuth: authorization server issuer changed (%s -> %s); dropping the stored "
                       "refresh token rather than sending it to a different issuer", stored, current)
        storage.strip_refresh_token()
        tokens.refresh_token = None


def prepare_oauth_config(server_name: str, server_url: str, oauth_config: dict | None) -> tuple[dict, HermesTokenStorage]:
    cfg = dict(oauth_config or {})
    _auth_flows.apply_oauth_provider_defaults(cfg, server_name=server_name, server_url=server_url)
    return cfg, _auth_flows.HermesTokenStorage(server_name)


def build_provider_kwargs(cfg: dict, storage: HermesTokenStorage, *, ssh_proxy_hint: bool) -> dict[str, Any]:
    port = _auth_flows._configure_callback_port(cfg, storage)
    client_metadata = _auth_flows._build_client_metadata(cfg)
    _auth_flows._maybe_preregister_client(storage, cfg, client_metadata)
    redirect_uri = (cfg.get("redirect_uri") or None) if ssh_proxy_hint else None
    return {
        "client_metadata": client_metadata,
        "storage": storage,
        "redirect_handler": _auth_flows._make_redirect_handler(port, redirect_uri=redirect_uri, redirect_host=cfg.get("redirect_host")),
        "callback_handler": _auth_flows._make_callback_waiter(port, cfg.get("_cimd_url"), timeout=float(cfg.get("timeout", 300))),
        "token_user_agent": _auth_flows.token_request_user_agent(cfg),
        "oauth_flow": cfg.get("flow", "browser"),
        "configured_client_id": cfg.get("client_id") or None,
        "configured_client_secret": cfg.get("client_secret") or None,
        **_auth_flows.cimd_provider_kwargs(cfg),
    }



def _config_fingerprint(oauth_config: Optional[dict]) -> str:
    if not oauth_config:
        return ""
    try:
        raw = json.dumps(oauth_config, sort_keys=True, default=str).encode("utf-8")
    except TypeError:
        raw = repr(oauth_config).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


@dataclass
class _ProviderEntry:
    server_url: str
    oauth_config: Optional[dict]
    config_fingerprint: str = ""
    provider: Optional[Any] = None
    last_mtime_ns: int = 0
    last_version: tuple = ()
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    pending_401: dict[str, asyncio.Future[bool]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.config_fingerprint:
            self.config_fingerprint = _config_fingerprint(self.oauth_config)




class MCPOAuthManager:
    def __init__(self) -> None:
        self._entries: dict[tuple[str, str], _ProviderEntry] = {}
        self._entries_lock = threading.Lock()
        self._inflight_tasks: set[asyncio.Task] = set()

    def get_or_build_provider(self, server_name: str, server_url: str, oauth_config: Optional[dict]) -> Optional[Any]:
        key = self._key(server_name)
        fp = _config_fingerprint(oauth_config)
        with self._entries_lock:
            entry = self._entries.get(key)
            if entry is not None and (entry.server_url != server_url or entry.config_fingerprint != fp):
                logger.info("MCP OAuth '%s': endpoint/config changed, discarding cache", server_name)
                entry = None
            if entry is None:
                entry = self._entries[key] = _ProviderEntry(
                    server_url=server_url,
                    oauth_config=oauth_config,
                    config_fingerprint=fp,
                )
            if entry.provider is None:
                entry.provider = self._build_provider(server_name, entry, key[0])
            return entry.provider

    @staticmethod
    def _key(server_name: str, hermes_home: str | Path | None = None) -> tuple[str, str]:
        from hermes_constants import get_hermes_home
        home = Path(hermes_home) if hermes_home is not None else get_hermes_home()
        return (str(home.expanduser().resolve(strict=False)), server_name)

    def _build_provider(self, server_name: str, entry: _ProviderEntry, home_key: str) -> Optional[Any]:
        try:
            from tools.mcp.auth.provider import HermesMCPOAuthProvider  # health: allow PLC0415 -- the SDK loads on the first OAuth connect, not at import
        except ImportError:
            logger.warning("MCP OAuth '%s': SDK auth module unavailable", server_name)
            return None
        from tools.mcp.auth.flows import get_dashboard_oauth_flow
        if not _auth_storage._OAUTH_AVAILABLE:
            return None
        cfg, storage = prepare_oauth_config(server_name, entry.server_url, entry.oauth_config)
        if get_dashboard_oauth_flow() is None and not _is_interactive() and not storage.has_cached_tokens():
            raise OAuthNonInteractiveError(
                f"MCP OAuth for '{server_name}': non-interactive environment and no cached tokens found "
                f"(looked for {storage._tokens_path()}). "
                f"Run `hermes mcp login {server_name}` interactively first to complete initial authorization."
            )
        return HermesMCPOAuthProvider(
            server_name=server_name,
            preregistered=bool(cfg.get("client_id")),
            hermes_home=home_key,
            server_url=entry.server_url,
            **build_provider_kwargs(cfg, storage, ssh_proxy_hint=False),
        )

    def remove(self, server_name: str, *, hermes_home: str | Path | None = None) -> _ProviderEntry | None:
        entry = self.evict(server_name, hermes_home=hermes_home)
        remove_oauth_tokens(server_name, hermes_home=hermes_home)
        logger.info("MCP OAuth '%s': evicted from cache and removed from disk", server_name)
        return entry

    def restore_entry(self, server_name: str, entry: _ProviderEntry | None, *, hermes_home: str | Path | None = None) -> None:
        if entry is None:
            return
        with self._entries_lock:
            self._entries.setdefault(self._key(server_name, hermes_home), entry)

    def evict(self, server_name: str, *, hermes_home: str | Path | None = None) -> _ProviderEntry | None:
        with self._entries_lock:
            return self._entries.pop(self._key(server_name, hermes_home), None)

    def close(self, *, loop: Optional[asyncio.AbstractEventLoop] = None, clear_entries: bool = True) -> None:
        with self._entries_lock:
            entries = list(self._entries.values())
            if clear_entries:
                self._entries.clear()
        for task in list(self._inflight_tasks):
            if loop is not None and task.get_loop() is not loop:
                continue
            if not task.done():
                task.cancel()
            self._inflight_tasks.discard(task)
        for entry in entries:
            for key, fut in list(entry.pending_401.items()):
                if loop is not None and fut.get_loop() is not loop:
                    continue
                if not fut.done():
                    fut.set_result(False)
                entry.pending_401.pop(key, None)

    async def invalidate_if_disk_changed(self, server_name: str, *, hermes_home: str | Path | None = None) -> bool:
        from utils import file_cache_version
        with self._entries_lock:
            entry = self._entries.get(self._key(server_name, hermes_home))
        if entry is None or entry.provider is None:
            return False
        async with entry.lock:
            try:
                version = file_cache_version(
                    _get_token_dir(hermes_home) / f"{_safe_filename(server_name)}.json",
                    always_digest=True,
                )
            except OSError:
                return False
            if version == entry.last_version:
                return False
            mtime_ns, entry.last_version = version[0], version
            old, entry.last_mtime_ns = entry.last_mtime_ns, mtime_ns
            if old == 0 and getattr(getattr(entry.provider, "context", None), "current_tokens", None) is not None:
                return False
            if hasattr(entry.provider, "_initialized"):
                entry.provider._initialized = False
            logger.info("MCP OAuth '%s': tokens file changed (mtime %d -> %d), forcing reload", server_name, old, mtime_ns)
            return True

    async def _recover_401(
        self,
        server_name: str,
        entry: _ProviderEntry,
        key: str,
        pending: asyncio.Future[bool],
        hermes_home: str | None,
    ) -> None:
        try:
            can_refresh = await self.invalidate_if_disk_changed(server_name, hermes_home=hermes_home)
            if not can_refresh:
                try:
                    can_refresh = bool(entry.provider.context.can_refresh_token()) if entry.provider is not None else False
                except Exception:
                    can_refresh = False
        except Exception as exc:
            logger.warning("MCP OAuth '%s': 401 handler failed: %s", server_name, exc)
            can_refresh = False
        finally:
            async with entry.lock:
                entry.pending_401.pop(key, None)
        if not pending.done():
            pending.set_result(can_refresh)

    async def handle_401(
        self,
        server_name: str,
        failed_access_token: Optional[str] = None,
        *,
        hermes_home: str | Path | None = None,
    ) -> bool:
        resolved_key = self._key(server_name, hermes_home)
        with self._entries_lock:
            entry = self._entries.get(resolved_key)
        if entry is None or entry.provider is None:
            return False
        token_key = failed_access_token or "<unknown>"
        owner_home = getattr(entry.provider, "_hermes_home", "") or resolved_key[0]
        async with entry.lock:
            pending = entry.pending_401.get(token_key)
            if pending is None:
                pending = entry.pending_401[token_key] = asyncio.get_running_loop().create_future()
                task = asyncio.create_task(self._recover_401(server_name, entry, token_key, pending, owner_home))
                self._inflight_tasks.add(task)
                task.add_done_callback(self._inflight_tasks.discard)
        try:
            return await pending
        except Exception:
            logger.warning("MCP OAuth '%s': awaiting 401 handler failed", server_name, exc_info=True)
            return False


_MANAGER: Optional[MCPOAuthManager] = None
_MANAGER_LOCK = threading.Lock()


def get_manager() -> MCPOAuthManager:
    global _MANAGER
    with _MANAGER_LOCK:
        if _MANAGER is None:
            _MANAGER = MCPOAuthManager()
        return _MANAGER


def reset_manager_for_tests() -> None:
    global _MANAGER
    with _MANAGER_LOCK:
        if _MANAGER is not None:
            _MANAGER.close()
        _MANAGER = None
