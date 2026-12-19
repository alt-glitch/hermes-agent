"""A provider account's usage windows and balance: the block `hermes usage` and `/usage` print (`main`'s
`agent/account_usage.py`).

`fetch(provider, ...)` resolves the credential a session would use for *provider* (the route resolver: the
profile's `.env`, the credential pool, `auth.json`) and asks the provider's account endpoint. None: no credential,
or no usage endpoint for that provider (`has_usage` tells which). OpenRouter's credits and key quota are fetched;
an Anthropic API key answers with `main`'s "only for OAuth-backed accounts" snapshot. Codex and Anthropic OAuth
windows need the model layer's token refresh on a 401 (`main` refreshes exactly the pool row that issued the
token) and the Codex workspace headers: not here yet, so a configured credential for them raises `NotReady`
rather than show windows fetched without them.
"""

import dataclasses
import datetime
from collections.abc import Mapping, Sequence

import httpx

from hermes.core import tls, units
from hermes.core.config.views import ModelSection
from hermes.core.endpoint import Endpoint
from hermes.model import AuthSnapshot, RouteError, RouteRequest, resolve
from hermes.model.client import proxy_for

# `main`'s built-in fetchers and its OpenCode Go provider plugin's usage hook.
USAGE_PROVIDERS = frozenset({"openai-codex", "anthropic", "openrouter", "opencode-go"})
OPENCODE_GO_USAGE = "https://opencode.ai/zen/go/v1/usage"   # literal: /usage exists only under /v1
_TIMEOUT = units.seconds(10)


class AuthError(Exception):
    """No credential where `main`'s fetch path raised its `AuthError` (the OpenCode Go hook) instead of saying so."""


class NotReady(Exception):
    """A credential is configured for a provider whose fetch this build does not make yet."""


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


def fetch(provider: str, environ: Mapping[str, str], config: Mapping[str, object], auth: AuthSnapshot, *,
          transport: httpx.BaseTransport | None = None) -> Snapshot | None:
    """The snapshot for *provider*, or None (no credential, or no endpoint). Network and HTTP errors raise.
    *transport* replaces the network (a test's stand-in for the provider)."""
    if not has_usage(provider):
        return None
    key, base_url = _credential(provider, environ, config, auth)
    if not key and provider == "opencode-go":
        # main's provider hook asks its runtime resolver, which raises for a missing key: a failed fetch there.
        raise AuthError("no OpenCode Go API key is configured")
    if not key:
        return None
    if provider == "openrouter":
        return _openrouter(key, base_url, environ, transport)
    if provider == "opencode-go":
        return _opencode_go(key, environ, transport)
    if provider == "anthropic" and not _anthropic_oauth(key):
        return Snapshot("anthropic", "oauth_usage_api", _now(), unavailable_reason=(
            "Anthropic account limits are only available for OAuth-backed Claude accounts."))
    raise NotReady(provider)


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


__all__ = ["AuthError", "NotReady", "Snapshot", "Window", "describe", "document", "fetch", "has_usage", "lines"]
