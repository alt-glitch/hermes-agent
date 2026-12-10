"""How a metadata probe reaches an endpoint: the offline switch, TLS policy, one bounded GET, and auth.

Inside :func:`offline` no probe runs: the resolver answers from what is already known locally (config,
the persisted cache, this process's probe memo, the static table), so a reader with no turn to pay for
a request (an idle session's status-bar meter) never makes one.

A probe authenticates the way the configured route authenticates that exact URL: the caller's credential
when it supplied one, else the key the runtime sends there (``model.base_url``'s credential, then the
pool or own key of the ``providers:`` entry owning the URL), plus the headers configured for it. No
saved key goes beside a live credential source (``key_cmd``, Entra ID) serving the URL, and nothing
configured for one URL reaches another. SECURITY: values are credentials; never log them.
"""

from __future__ import annotations

import contextvars
import hashlib
import logging
import sys
import threading
import time
from collections.abc import Generator
from contextlib import contextmanager
from typing import Any

from providers.endpoint import Endpoint

logger = logging.getLogger(__name__)

# None outside offline(); inside it, the config dict the resolution reads (None = the ambient profile's).
_OFFLINE: contextvars.ContextVar[tuple | None] = contextvars.ContextVar("model_metadata_offline", default=None)
TOTAL_DEADLINE_S = 15.0  # wall-clock cap on one probe (headers + body), on top of per-op timeouts


@contextmanager
def offline(config: dict | None = None) -> Generator[None]:
    """Resolve without the network, credentials or cache writes for this context, reading *config*
    (a session's own, e.g. a frozen worker's) for the config-only steps."""
    token = _OFFLINE.set((config,))
    try:
        yield
    finally:
        _OFFLINE.reset(token)


def is_offline() -> bool:
    return _OFFLINE.get() is not None


def offline_config() -> dict | None:
    """The config an :func:`offline` block bound, else None (read the ambient profile's)."""
    bound = _OFFLINE.get()
    return bound[0] if bound is not None else None


def resolve_verify(base_url: str = "") -> Any:
    """The httpx ``verify`` value chat uses for *base_url* (its custom CA bundle / ssl_verify)."""
    from agent.ssl_verify import resolve_httpx_verify

    settings: dict = {}
    if base_url:
        try:
            from hermes_cli.config import get_custom_provider_tls_settings

            settings = get_custom_provider_tls_settings(base_url)
        except Exception:  # health: allow BLE001 -- metadata stays optional when config discovery fails
            logger.debug("TLS settings lookup failed for %s", base_url, exc_info=True)
    return resolve_httpx_verify(ca_bundle=settings.get("ssl_ca_cert"), ssl_verify=settings.get("ssl_verify"),
                                base_url=base_url)


def request(method: str, url: str, *, headers=None, params=None, json=None, timeout: Any = 10.0, verify=None):
    """One bounded request; a redirect to another origin drops the private headers. Returns the
    httpx response with its body read (only for a success; a rejection closes on its headers)."""
    import httpx

    from agent.deadline import DeadlineExpired, run_bounded_sync

    origin = _origin(url)
    private = {name.lower() for name in headers or {} if name.lower() not in {"accept", "user-agent"}}
    private.update({"authorization", "cookie", "proxy-authorization"})

    def scope_credentials(req: httpx.Request) -> None:
        if _origin(str(req.url)) != origin:
            for name in private:
                req.headers.pop(name, None)

    if isinstance(timeout, tuple):
        timeout = httpx.Timeout(timeout[1], connect=timeout[0])
    with httpx.Client(verify=resolve_verify() if verify is None else verify, timeout=timeout,
                      follow_redirects=True, event_hooks={"request": [scope_credentials]}) as client:
        def fetch() -> httpx.Response:
            response = client.send(client.build_request(method, url, headers=headers, params=params, json=json),
                                   stream=True)
            try:
                if response.is_success:
                    response.read()
            finally:
                response.close()
            return response

        # httpx timeouts bound each socket op, not the exchange: a trickling body or a hung DNS lookup
        # would otherwise hold the caller (session.create resolves the window through a probe).
        bounded = run_bounded_sync(fetch, TOTAL_DEADLINE_S, label=f"model metadata {origin}")
        if bounded.timed_out:
            raise DeadlineExpired(f"model metadata {origin}", TOTAL_DEADLINE_S)
        return bounded.value


def get(url: str, **kwargs: Any):
    return request("GET", url, **kwargs)


def _origin(url: str) -> str:
    parsed = Endpoint.parse(url)
    return parsed.origin if parsed else url


def localhost_to_ipv4(url: str) -> str:
    """``localhost`` HOST -> ``127.0.0.1`` for the request only (Windows dual-stack tries ::1 first and pays
    a ~2 s connect timeout on IPv4-only servers). Cache keys keep the configured spelling."""
    head, sep, rest = url.partition("://")
    if sep and (rest == "localhost" or rest.startswith(("localhost:", "localhost/"))):
        return f"{head}://127.0.0.1{rest[len('localhost'):]}"
    return url


# ── probe credentials ──────────────────────────────────────────────────────────────────────────────
_AUTH_TTL_S = 60.0  # a probe burst and a pricing loop reuse one config lookup; a config edit re-resolves
_AUTH_MAX = 64
_auth_lock = threading.Lock()
_auth_resolved: dict[tuple[str, str], tuple[float, Any, str, dict[str, str]]] = {}


def _configured_auth(url: str) -> tuple[str, dict[str, str]]:
    """``(key, headers)`` configured for *url* in the bound profile ("" / {} when none or unreadable)."""
    from hermes_cli.config import get_config_path, load_config
    from hermes_cli.config_backend import ConfigBackendUnavailable, config_cache_version_or_none
    from hermes_constants import get_hermes_home

    slot, now = (str(get_hermes_home()), url.strip().rstrip("/")), time.monotonic()
    try:  # a remote config backend's version read can raise its outage (a SystemExit) too
        version = config_cache_version_or_none(get_config_path())
        hit = _auth_resolved.get(slot)
        if hit is not None and hit[1] == version and now - hit[0] < _AUTH_TTL_S:
            return hit[2], hit[3]
        cfg = load_config()
        raw_model = cfg.get("model")
        model_cfg = raw_model if isinstance(raw_model, dict) else {}
        key, headers = _configured_key(model_cfg, slot[1]).strip(), _configured_headers(cfg, model_cfg, slot[1])
    except (Exception, ConfigBackendUnavailable):  # health: allow BLE001 -- the backend's outage is a SystemExit
        logger.debug("Probe credential lookup failed; probing %s without configured auth", slot[1], exc_info=True)
        return "", {}
    with _auth_lock:
        if len(_auth_resolved) >= _AUTH_MAX:
            _auth_resolved.pop(min(_auth_resolved, key=lambda k: _auth_resolved[k][0]), None)
        _auth_resolved[slot] = (now, version, key, headers)
    return key, headers


def _configured_key(model_cfg: dict[str, Any], url: str) -> str:
    from hermes_cli.runtime_provider_custom import _named_entry_probe_key, _owning_entry, _rp, main_endpoint_probe_selection

    own = main_endpoint_probe_selection(model_cfg, url)
    if own is not None:  # "" = the runtime sends no saved key here (keyless row, key_cmd or Entra ID)
        return own
    rp = _rp()
    entry = _owning_entry(rp, url)
    return (_named_entry_probe_key(rp, entry, url) or "") if entry else ""


def _configured_headers(cfg: dict[str, Any], model_cfg: dict[str, Any], url: str) -> dict[str, str]:
    from hermes_cli.config_providers import get_custom_provider_extra_headers
    from hermes_cli.runtime_provider_custom import _is_model_base_url

    headers: dict[str, str] = {}
    if _is_model_base_url(model_cfg, url):
        for name in ("default_headers", "extra_headers"):
            block = model_cfg.get(name)
            if isinstance(block, dict):
                headers.update({str(k): str(v) for k, v in block.items() if v is not None})
    headers.update(get_custom_provider_extra_headers(url, config=cfg))
    return headers


def _route_root(url: str) -> tuple[str, str, int | None, str] | None:
    parsed = Endpoint.parse(url)
    return (parsed.scheme, parsed.host, parsed.port, parsed.path.removesuffix("/v1")) if parsed else None


def _live_credential_source_serves(url: str) -> bool:
    """True when this context's live main runtime authenticates *url* with a credential source; read per
    call (the runtime is context-local while the auth memo is process-wide)."""
    mod = sys.modules.get("agent.auxiliary_client")
    if mod is None:
        return False
    try:
        runtime_main_value = mod._runtime_main_value
        if not callable(runtime_main_value("api_key")):
            return False
        live_url = str(runtime_main_value("base_url") or "")
    except Exception:  # health: allow BLE001 -- unknown runtime: send no saved key
        logger.debug("Live runtime lookup failed; probing %s without a saved key", url, exc_info=True)
        return True
    return not live_url or _route_root(live_url) == _route_root(url)


def probe_api_key(api_key: object, url: str) -> object:
    """*api_key* when the caller supplied one (a token source included), else the configured key, unless
    a live credential source serves *url* (then none: a probe never mints a saved account's token)."""
    if api_key or not url or _live_credential_source_serves(url):
        return api_key
    return _configured_auth(url)[0]


def _materialize(api_key: object) -> str:
    try:
        token = api_key() if callable(api_key) else api_key
    except Exception:  # health: allow BLE001 -- never send a callable's repr or log its mint error
        return ""
    return token.strip() if isinstance(token, str) else ""


def probe_headers(api_key: object, url: str) -> dict[str, str]:
    """The bearer of :func:`probe_api_key` plus the headers configured for *url*."""
    token = _materialize(probe_api_key(api_key, url))
    configured = _configured_auth(url)[1] if url else {}
    return {**({"Authorization": f"Bearer {token}"} if token else {}), **configured}


def fingerprint(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8", "replace")).hexdigest()[:16] if value else ""


def auth_slot(api_key: object, url: str) -> str:
    """Which credential a probe of *url* sends, as a non-secret memo slot: a catalog fetched with one
    key never answers a lookup made with another. A token source is never minted for this: one with a
    stable ``cache_identity`` gets that slot, any other callable a per-object slot ("minted:")."""
    if api_key is None or isinstance(api_key, str):
        slot = fingerprint(api_key or "")
    elif isinstance(identity := getattr(api_key, "cache_identity", None), str) and identity:
        slot = f"source:{fingerprint(identity)}"
    else:
        slot = f"minted:{id(api_key):x}"
    configured = _configured_auth(url)[1] if url else {}
    return f"{slot}|h:{fingerprint(repr(sorted(configured.items())))}" if configured else slot
