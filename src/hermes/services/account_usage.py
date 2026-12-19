"""A provider account's usage windows and balance: the block `hermes usage` and `/usage` print (`main`'s
`agent/account_usage.py`).

`fetch(provider, ...)` resolves the credential a session would use for *provider* (the route resolver: the
profile's `.env`, the credential pool, `auth.json`) and asks the provider's account endpoint. None: no credential,
or no usage endpoint for that provider (`has_usage` tells which). OpenRouter's credits and key quota are fetched;
an Anthropic API key answers with `main`'s "only for OAuth-backed accounts" snapshot. A ChatGPT (Codex) sign-in's
windows come from the Codex backend with the workspace its token names; a token due for renewal is renewed first
and a 401 renews it once and asks again, as `main`'s fetch does. A Claude sign-in's windows come from Anthropic's
OAuth usage endpoint; a 401 renews exactly the sign-in that issued the token (never an environment token) and
asks again.
"""

import dataclasses
import datetime
from collections.abc import Callable, Mapping, Sequence

import httpx

from hermes.core import tls, units
from hermes.core.config.views import ModelSection
from hermes.core.endpoint import Endpoint
from hermes.model import AuthSnapshot, AuthStore, RouteError, RouteRequest, resolve
from hermes.model.client import proxy_for
from hermes.model.credentials import Pool, seed
from hermes.model.credentials.login import anthropic, codex
from hermes.model.credentials.oauth import GrantRef, Places, RefreshError, refresh
from hermes.model.credentials.query import credential_for

# `main`'s built-in fetchers and its OpenCode Go provider plugin's usage hook.
USAGE_PROVIDERS = frozenset({"openai-codex", "anthropic", "openrouter", "opencode-go"})
OPENCODE_GO_USAGE = "https://opencode.ai/zen/go/v1/usage"   # literal: /usage exists only under /v1
_TIMEOUT = units.seconds(10)


class AuthError(Exception):
    """No credential where `main`'s fetch path raised its `AuthError` (the OpenCode Go hook) instead of saying so."""


class Unavailable(Exception):
    """Credentials are configured but none can be used now (every one cooling down or disabled): `main`'s
    `UsageCredentialUnavailable` (db442745f0), said as it is, never as "no credential"."""

    def __init__(self) -> None:
        super().__init__("every configured credential is cooling down or disabled")


@dataclasses.dataclass(frozen=True, slots=True)
class Window:
    """One usage window. `tail` is when it resets (a time) or what to say instead (a note), when known."""

    label: str
    used_percent: float | None = None
    tail: datetime.datetime | str | None = None


@dataclasses.dataclass(frozen=True, slots=True)
class Snapshot:
    provider: str
    source: str
    fetched_at: datetime.datetime
    title: str = "Account limits"
    plan: str | None = None
    windows: tuple[Window, ...] = ()
    details: tuple[str, ...] = ()
    unavailable_reason: str | None = None


def has_usage(provider: str) -> bool:
    return provider in USAGE_PROVIDERS


def _now() -> datetime.datetime:
    return datetime.datetime.now(datetime.UTC)


def _credential(provider: str, environ: Mapping[str, str], config: Mapping[str, object],
                auth: AuthSnapshot) -> tuple[str, str]:
    """(key, base URL) of the route a session for *provider* resolves; ("", "") when it holds no credential."""
    model = ModelSection.of(config)
    own = model.provider.strip().lower() == provider
    request = RouteRequest(provider=provider, model="usage", config=config,
                           base_url=model.base_url.strip() if own else "")
    try:
        route = resolve(request, environ, auth=auth)
    except (RouteError, ValueError):
        return "", ""
    return route.api_key.reveal().strip(), route.endpoint.url.rstrip("/")


def fetch(provider: str, environ: Mapping[str, str], config: Mapping[str, object], store: AuthStore,
          places: Places, *, transport: httpx.BaseTransport | None = None) -> Snapshot | None:
    """The snapshot for *provider*, or None (no credential, or no endpoint). Network and HTTP errors raise, and
    `Unavailable` when a Codex pool holds rows but none can be used.
    *places*: where other programs' sign-ins live (a renewed Codex pair is written where it was read).
    *transport* replaces the network (a test's stand-in for the provider)."""
    if not has_usage(provider):
        return None
    key, base_url = _credential(provider, environ, config, store.read())
    if not key and provider == "opencode-go":
        # main's provider hook asks its runtime resolver, which raises for a missing key: a failed fetch there.
        raise AuthError("no OpenCode Go API key is configured")
    if not key and provider == "openai-codex" and store.read().rows(provider) and not Pool(
            store, provider, environ).available():
        raise Unavailable()   # rows, none usable now; a usable row this route did not take is not "cooling down"
    if not key:
        return None
    if provider == "openrouter":
        return _openrouter(key, base_url, environ, transport)
    if provider == "opencode-go":
        return _opencode_go(key, environ, transport)
    if provider == "anthropic" and not _anthropic_oauth(key):
        return Snapshot("anthropic", "oauth_usage_api", _now(), unavailable_reason=(
            "Anthropic account limits are only available for OAuth-backed Claude accounts."))
    if provider == "anthropic":
        sources = seed.Sources(environ, config, places.home, places.user_home, places.keychain)
        return _anthropic(store, places, sources, key,
                          lambda: _credential(provider, environ, config, store.read())[0], transport)
    return _codex(store, places, key, base_url, environ, transport)


ANTHROPIC_USAGE = "https://api.anthropic.com/api/oauth/usage"
_ANTHROPIC_WINDOWS = (("five_hour", "Current session"), ("seven_day", "Current week"), ("seven_day_opus", "Opus week"),
                      ("seven_day_sonnet", "Sonnet week"))


def _anthropic(store: AuthStore, places: Places, sources: seed.Sources, key: str, again: Callable[[], str],
               transport: httpx.BaseTransport | None) -> Snapshot:
    """The Claude plan's windows and extra usage (`main`'s `_fetch_anthropic_account_usage`). On a 401 the sign-in
    that issued *key* is renewed once (a token from the environment or without refresh material is not); when
    none holds *key* any more another process renewed it, and *again* (the route read anew) gives its successor."""
    environ = sources.environ
    proxy = proxy_for(Endpoint.parse(ANTHROPIC_USAGE), environ)
    with httpx.Client(timeout=units.seconds(15), verify=tls.context(environ), trust_env=False, transport=transport,
                      proxy=proxy.request_url if proxy and transport is None else None) as client:

        def ask(bearer: str) -> httpx.Response:
            return client.get(ANTHROPIC_USAGE, headers={
                "Authorization": f"Bearer {bearer}", "Accept": "application/json", "Content-Type": "application/json",
                "anthropic-beta": "oauth-2025-04-20", "User-Agent": "claude-code/2.1.0"})

        response = ask(key)
        if response.status_code == 401 and (renewed := _renewed_anthropic(store, places, sources, key, again)):
            response = ask(renewed)
        response.raise_for_status()
        body = response.json() or {}
    payload = body if isinstance(body, Mapping) else {}
    windows = []
    for field, label in _ANTHROPIC_WINDOWS:
        window = payload.get(field)
        window = window if isinstance(window, Mapping) else {}
        used = _number(window.get("utilization"))
        if used is None:
            continue
        windows.append(Window(label, used * 100 if used <= 1 else used, _moment(window.get("resets_at"))))
    extra = payload.get("extra_usage")
    extra = extra if isinstance(extra, Mapping) else {}
    spent, limit = _number(extra.get("used_credits")), _number(extra.get("monthly_limit"))
    details = ()
    if extra.get("is_enabled") and spent is not None and limit is not None:
        details = (f"Extra usage: {spent:.2f} / {limit:.2f} {extra.get('currency') or 'USD'}",)
    return Snapshot("anthropic", "oauth_usage_api", _now(), windows=tuple(windows), details=details)


def _renewed_anthropic(store: AuthStore, places: Places, sources: seed.Sources, stale: str,
                       again: Callable[[], str]) -> str | None:
    """`main`'s `_refresh_anthropic_usage_token`: a successor for the refused *stale* token, or None. The pool is
    read as `main`'s `load_pool` leaves it (the environment's and other programs' logins seeded as rows)."""
    issuer = next((row for row in seed.load(store, "anthropic", sources) if row.secret.reveal() == stale), None)
    if issuer is None:
        current = again().strip()
        return current if current != stale and _anthropic_oauth(current) else None
    if not issuer.is_oauth or not issuer.refresh_token:
        return None
    try:
        # A row that mirrors the sign-in (Claude Code's file) renews the sign-in itself, as `hermes auth refresh` does.
        mirrored = bool(anthropic.SPEC.mirror) and issuer.source == anthropic.SPEC.mirror
        ref = GrantRef("anthropic", None if mirrored else issuer.id)
        renewed = refresh(store, ref, force=True, failed_access_token=stale, places=places)
    except RefreshError:
        return None
    return renewed.access_token if renewed.access_token and renewed.access_token != stale else None


# The Codex backend's published windows by `limit_window_seconds` (5 h and 7 days); else by position.
_CODEX_WINDOWS = {18000: "Session", 604800: "Weekly"}
_CODEX_POSITIONS = (("primary_window", "Session"), ("secondary_window", "Weekly"))


def codex_usage_url(base_url: str) -> str:
    """`main`'s `_codex_backend_urls`: a `/backend-api` base uses ChatGPT's `/wham/` paths, any other `/api/codex/`."""
    base = (base_url.strip().rstrip("/") or codex.BASE_URL).removesuffix("/codex")
    return base + ("/wham" if "/backend-api" in base else "/api/codex") + "/usage"


def _codex(store: AuthStore, places: Places, key: str, base_url: str, environ: Mapping[str, str],
           transport: httpx.BaseTransport | None) -> Snapshot | None:
    """The ChatGPT plan's windows, banked resets and credits (`main`'s `_fetch_codex_account_usage`): *key*, the
    token a session would send to *base_url*, renewed first when its sign-in is due; a 401 renews it once and asks
    again. A key no sign-in issued (a pasted token) is asked with as it is."""
    endpoint = Endpoint.parse(base_url or codex.BASE_URL)
    signed_in = credential_for(store, "openai-codex", Endpoint.parse(codex.BASE_URL), environ, places=places)
    grant = signed_in.grant if signed_in is not None and signed_in.secret.reveal() == key else None
    token = key
    if grant is not None and signed_in is not None and signed_in.refresh_due:
        token = refresh(store, grant, places=places).access_token
    state = store.read().provider_state("openai-codex") or {}
    tokens = state.get("tokens")
    account = str(tokens.get("account_id") or "").strip() if isinstance(tokens, Mapping) else ""
    url = codex_usage_url(endpoint.url)
    proxy = proxy_for(Endpoint.parse(url), environ)
    with httpx.Client(timeout=units.seconds(15), verify=tls.context(environ), trust_env=False, transport=transport,
                      proxy=proxy.request_url if proxy and transport is None else None) as client:

        def ask(bearer: str) -> httpx.Response:
            headers = {"Authorization": f"Bearer {bearer}", "Accept": "application/json", "User-Agent": "codex-cli",
                       **codex.account_headers(bearer), **({"ChatGPT-Account-ID": account} if account else {})}
            return client.get(url, headers=headers)

        response = ask(token)
        if response.status_code == 401 and grant is not None:
            try:
                renewed = refresh(store, grant, force=True, failed_access_token=token, places=places)
            except RefreshError:
                response.raise_for_status()
                raise
            response = ask(renewed.access_token)
        response.raise_for_status()
        body = response.json() or {}
    payload = body if isinstance(body, Mapping) else {}
    rate = payload.get("rate_limit")
    rate = rate if isinstance(rate, Mapping) else {}
    windows = []
    for key, label in _CODEX_POSITIONS:
        window = rate.get(key)
        window = window if isinstance(window, Mapping) else {}
        span = _number(window.get("limit_window_seconds"))
        used = _number(window.get("used_percent"))
        if used is None:
            continue
        windows.append(Window(_CODEX_WINDOWS.get(int(span), label) if span is not None else label, used,
                              _moment(window.get("reset_at"))))
    details = []
    banked = payload.get("rate_limit_reset_credits")
    count = _number(banked.get("available_count")) if isinstance(banked, Mapping) else None
    if count is not None and int(count) > 0:
        details.append(f"You have {int(count)} reset{'s' if int(count) != 1 else ''} banked - use /usage reset to "
                       "activate")
    credits = payload.get("credits")
    credits = credits if isinstance(credits, Mapping) else {}
    balance = _number(credits.get("balance"))
    if credits.get("has_credits") and balance is not None:
        details.append(f"Credits balance: ${balance:.2f}")
    elif credits.get("has_credits") and credits.get("unlimited"):
        details.append("Credits balance: unlimited")
    plan = str(payload.get("plan_type") or "").strip()
    return Snapshot("openai-codex", "usage_api", _now(), plan=plan.replace("_", " ").replace("-", " ").title() or None,
                    windows=tuple(windows), details=tuple(details))


def _moment(value: object) -> datetime.datetime | None:
    """`main`'s `_parse_dt`: epoch seconds, or ISO text (a trailing Z is UTC, a naive time is UTC)."""
    if isinstance(value, int | float) and not isinstance(value, bool):
        return datetime.datetime.fromtimestamp(float(value), tz=datetime.UTC)
    text = value.strip() if isinstance(value, str) else ""
    if not text:
        return None
    try:
        moment = datetime.datetime.fromisoformat(text[:-1] + "+00:00" if text.endswith("Z") else text)
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=datetime.UTC)


def _anthropic_oauth(key: str) -> bool:
    """`main`'s `_is_oauth_token`: an OAuth or setup token (sk-ant-oat*, a JWT, cc-), not a Console API key."""
    if not key or key.startswith(("sk-ant-api", "sk-ant-usr", "sk-ant-svc", "sk-ant-admin")):
        return False
    return key.startswith(("sk-ant-", "eyJ", "cc-"))


def _number(value: object) -> float | None:
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) else None


def _openrouter(key: str, base_url: str, environ: Mapping[str, str],
                transport: httpx.BaseTransport | None = None) -> Snapshot:
    """`/credits` (the balance) and `/key` (this key's quota and spend; best effort)."""
    proxy = proxy_for(Endpoint.parse(base_url), environ)
    headers = {"Authorization": f"Bearer {key}", "Accept": "application/json"}
    with httpx.Client(timeout=_TIMEOUT, verify=tls.context(environ), trust_env=False, transport=transport,
                      proxy=proxy.request_url if proxy and transport is None else None) as client:

        def data(resource: str) -> Mapping[str, object]:
            response = client.get(f"{base_url}/{resource}", headers=headers)
            response.raise_for_status()
            body = response.json() or {}
            found = body.get("data") if isinstance(body, Mapping) else None
            return found if isinstance(found, Mapping) else {}

        credits = data("credits")
        try:
            quota = data("key")
        except (httpx.HTTPError, ValueError):
            quota = {}
    balance = (_number(credits.get("total_credits")) or 0.0) - (_number(credits.get("total_usage")) or 0.0)
    details = [f"Credits balance: ${max(0.0, balance):.2f}"]
    windows: list[Window] = []
    limit, remaining, usage = (_number(quota.get(k)) for k in ("limit", "limit_remaining", "usage"))
    resets = str(quota.get("limit_reset") or "").strip()
    if limit is not None and limit > 0 and remaining is not None and 0 <= remaining <= limit:
        parts = [f"${remaining:.2f} of ${limit:.2f} remaining", *([f"resets {resets}"] if resets else [])]
        windows.append(Window("API key quota", (limit - remaining) / limit * 100, " • ".join(parts)))
    if usage is not None:
        spent = [f"API key usage: ${usage:.2f} total"]
        for field, label in (("usage_daily", "today"), ("usage_weekly", "this week"), ("usage_monthly", "this month")):
            value = _number(quota.get(field))
            if value is not None and value > 0:
                spent.append(f"${value:.2f} {label}")
        details.append(" • ".join(spent))
    return Snapshot("openrouter", "credits_api", _now(), windows=tuple(windows), details=tuple(details))


def _opencode_go(key: str, environ: Mapping[str, str], transport: httpx.BaseTransport | None = None) -> Snapshot:
    """The Go subscription's percent windows (rolling, weekly, monthly) and when each resets."""
    proxy = proxy_for(Endpoint.parse(OPENCODE_GO_USAGE), environ)
    with httpx.Client(timeout=_TIMEOUT, verify=tls.context(environ), trust_env=False, transport=transport,
                      proxy=proxy.request_url if proxy and transport is None else None) as client:
        response = client.get(OPENCODE_GO_USAGE,
                              headers={"Authorization": f"Bearer {key}", "Accept": "application/json"})
        response.raise_for_status()
        body = response.json() or {}
    usage = body.get("usage") if isinstance(body, Mapping) else None
    usage = usage if isinstance(usage, Mapping) else {}
    windows = []
    for field, label in (("rolling", "Rolling window"), ("weekly", "Weekly"), ("monthly", "Monthly")):
        window = usage.get(field)
        percent = window.get("percent") if isinstance(window, Mapping) else None
        if not isinstance(window, Mapping) or percent is None:
            continue
        raw = str(window.get("resetsAt") or "").replace("Z", "+00:00")
        windows.append(Window(label, float(percent), datetime.datetime.fromisoformat(raw) if raw else None))
    return Snapshot("opencode-go", "go_usage_api", _now(), windows=tuple(windows))


def _reset(at: datetime.datetime) -> str:
    """`main`'s `_format_reset`: the local time, and how long until it."""
    stamp = at.astimezone().strftime("%Y-%m-%d %H:%M %Z")
    total = int((at - _now()).total_seconds())
    if total <= 0:
        return f"now ({stamp})"
    hours, rest = divmod(total, 3600)
    minutes = rest // 60
    if hours >= 24:
        days, hours = divmod(hours, 24)
        return f"in {days}d {hours}h ({stamp})"
    return f"in {hours}h {minutes}m ({stamp})" if hours else f"in {minutes}m ({stamp})"


def lines(snapshot: Snapshot) -> list[str]:
    """`main`'s `render_account_usage_lines` (the plain block)."""
    plan = f" ({snapshot.plan})" if snapshot.plan else ""
    out = [f"📈 {snapshot.title}", f"Provider: {snapshot.provider}{plan}"]
    for window in snapshot.windows:
        if window.used_percent is None:
            text = f"{window.label}: unavailable"
        else:
            used = float(window.used_percent)
            text = f"{window.label}: {max(0, round(100 - used))}% remaining ({max(0, round(used))}% used)"
        if isinstance(window.tail, datetime.datetime):
            text += f" • resets {_reset(window.tail)}"
        elif window.tail:
            text += f" • {window.tail}"
        out.append(text)
    out.extend(snapshot.details)
    if snapshot.unavailable_reason:
        out.append(f"Unavailable: {snapshot.unavailable_reason}")
    return out


def document(snapshot: Snapshot) -> dict[str, object]:
    """`hermes usage --json` (`main`'s documented schema: keys only ever added)."""
    windows: Sequence[dict[str, object]] = [
        {"label": w.label, "used_percent": w.used_percent,
         "resets_at": w.tail.isoformat() if isinstance(w.tail, datetime.datetime) else None,
         "detail": w.tail if isinstance(w.tail, str) else None}
        for w in snapshot.windows]
    return {"provider": snapshot.provider, "source": snapshot.source, "title": snapshot.title, "plan": snapshot.plan,
            "fetched_at": snapshot.fetched_at.isoformat(), "windows": list(windows),
            "details": list(snapshot.details), "unavailable_reason": snapshot.unavailable_reason}


def describe(error: BaseException) -> str:
    """`main`'s `describe_fetch_error`: an HTTP status with its standard phrase, else the class name only (a
    transport's message is free text that may carry a credential)."""
    name = type(error).__name__
    if isinstance(error, httpx.HTTPStatusError):
        code = error.response.status_code
        return f"{name}: HTTP {code} {httpx.codes.get_reason_phrase(code)}".rstrip()
    return name


__all__ = ["AuthError", "Snapshot", "Unavailable", "Window", "codex_usage_url", "describe", "document", "fetch",
           "has_usage", "lines"]
