"""What a stored token count cost, estimated without asking the network.

A route (billing provider, model, base URL) is priced from, in order: the bundled list prices
(`pricing.json`), the OpenRouter catalog `main` cached at `<home>/cache/openrouter_model_metadata.json`
(for OpenRouter routes), and the models.dev catalog cached at `<home>/models_dev_cache.json` (for a
first-party API reached directly). `openai-codex` is a subscription: included, never invoiced. A
route none of these knows is `unknown`, never `$0`: the report counts such sessions apart (#77223).
"""

from __future__ import annotations

import enum
import functools
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from importlib import resources
from pathlib import Path
from urllib.parse import urlsplit

_MILLION = Decimal(1_000_000)
_NOUS_BASE_URL = "https://inference-api.nousresearch.com/v1"
# Hermes provider names the bundled table keys under another name.
_TABLE_PROVIDER = {"anthropic": "anthropic", "openai": "openai", "openai-api": "openai", "minimax": "minimax",
                   "minimax-cn": "minimax-cn"}
_GOOGLE_NAMES = frozenset({"google", "gemini", "vertex", "google-gemini", "google-ai-studio", "google-vertex",
                           "vertex-ai"})
# First-party APIs whose models.dev card is the vendor's own list price: billing provider -> API domain.
_DIRECT_DOMAINS = {"openai": "openai.com", "xai": "x.ai", "anthropic": "anthropic.com", "google": "googleapis.com",
                   "deepseek": "deepseek.com", "xiaomi": "xiaomimimo.com"}
_BEDROCK_SCOPES = ("global.", "us.", "eu.", "apac.", "ap.", "au.", "jp.", "ca.", "sa.", "me.", "af.")
_DOTTED = re.compile(r"(\d+)\.(\d+)")


class CostStatus(enum.StrEnum):
    ESTIMATED = "estimated"
    INCLUDED = "included"   # a subscription route: no provider invoice for the usage
    UNKNOWN = "unknown"     # no price for the route, or none for a bucket it used


@dataclass(frozen=True, slots=True)
class Tokens:
    input: int = 0
    output: int = 0
    cache_read: int = 0
    cache_write: int = 0

    @property
    def prompt(self) -> int:
        return self.input + self.cache_read + self.cache_write


@dataclass(frozen=True, slots=True)
class Rates:
    """USD per million tokens per bucket (input, output, cache read, cache write); None: not priced.
    Past `above_tokens` prompt tokens the `above` rates replace the base ones for the whole request."""

    per_million: tuple[Decimal | None, Decimal | None, Decimal | None, Decimal | None]
    above_tokens: int | None = None
    above: tuple[Decimal | None, Decimal | None, Decimal | None, Decimal | None] = (None, None, None, None)
    per_request: Decimal | None = None


@dataclass(frozen=True, slots=True)
class Estimate:
    amount: Decimal | None
    status: CostStatus


@dataclass(frozen=True, slots=True)
class _Route:
    provider: str
    model: str
    base_url: str


def _four(values: list[str | None]) -> tuple[Decimal | None, Decimal | None, Decimal | None, Decimal | None]:
    padded = [Decimal(v) if v is not None else None for v in values] + [None] * (4 - len(values))
    return padded[0], padded[1], padded[2], padded[3]


@functools.cache
def _table() -> Mapping[tuple[str, str], Rates]:
    data = json.loads(resources.files(__package__).joinpath("pricing.json").read_text(encoding="utf-8"))
    return {(row["provider"], row["model"]): Rates(_four(row["rates"]), row.get("above_tokens"),
                                                    _four(row.get("above", [])))
            for row in data["rows"]}


def _host(url: str) -> str:
    raw = url.strip()
    if not raw:
        return ""
    try:
        return (urlsplit(raw if "://" in raw else f"//{raw}").hostname or "").lower().rstrip(".")
    except ValueError:
        return ""


def _on(url: str, domain: str) -> bool:
    host = _host(url)
    return bool(host) and (host == domain or host.endswith("." + domain))


def _route(model_name: str, provider: str | None, base_url: str | None) -> _Route | None:
    """The billing route a stored session names; None for a subscription route (included)."""
    name, model, url = (provider or "").strip().lower(), (model_name or "").strip(), base_url or ""
    if not name and "/" in model and model.split("/", 1)[0] in ("anthropic", "openai", "google"):
        name, model = model.split("/", 1)
    bare = model.split("/")[-1]
    if name == "openai-codex":
        return None
    if name == "openrouter" or _on(url, "openrouter.ai"):
        return _Route("openrouter", model, url)
    if name == "nous" or _on(url, "inference-api.nousresearch.com"):
        return _Route("nous", model, url or _NOUS_BASE_URL)
    table = _TABLE_PROVIDER.get(name)
    if table is None and (name in _GOOGLE_NAMES or _on(url, "aiplatform.googleapis.com")
                          or _on(url, "generativelanguage.googleapis.com")):
        table = "google"
    elif table is None and (name == "fireworks" or _on(url, "api.fireworks.ai")):
        table = "fireworks"
    if table:
        if table == "openai" and (not url or _on(url, "api.openai.com")) and bare.lower().endswith("-900k"):
            bare = bare[:-len("-900k")]  # Hermes' picker alias for the same model with a larger window
        return _Route(table, bare, url)
    if name in ("custom", "local") or _host(url) in ("localhost", "127.0.0.1"):
        return _Route(name or "custom", model, url)
    return _Route(name or "unknown", bare if model else "", url)


def _normalized(provider: str, model: str) -> str:
    """Anthropic's dotted versions (opus-4.7) and Bedrock's scoped, dated ids name a table row too."""
    if provider == "anthropic":
        return _DOTTED.sub(r"\1-\2", model.removeprefix("anthropic/"))
    if provider == "bedrock":
        name = next((model[len(p):] for p in _BEDROCK_SCOPES if model.startswith(p)), model)
        name = _DOTTED.sub(r"\1-\2", name)
        for trailer in (r":\d+$", r"-v\d+$", r"-\d{8}$"):
            name = re.sub(trailer, "", name)
        return name
    return model


def _decimal(raw: object) -> Decimal | None:
    if raw is None or isinstance(raw, bool):
        return None
    try:
        return Decimal(str(raw))
    except InvalidOperation:
        return None


def _read_json(path: Path) -> Mapping[str, object]:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


class PriceBook:
    """The prices one profile can name offline. Each catalog file is read at most once."""

    def __init__(self, home: Path) -> None:
        self._home = home
        self._openrouter: Mapping[str, object] | None = None
        self._models_dev: Mapping[str, object] | None = None

    def estimate(self, model: str, tokens: Tokens, provider: str | None, base_url: str | None) -> Estimate:
        route = _route(model, provider, base_url)
        if route is None:
            return Estimate(Decimal(0), CostStatus.INCLUDED)
        rates = self._rates(route)
        if rates is None:
            return Estimate(None, CostStatus.UNKNOWN)
        above = rates.above_tokens is not None and tokens.prompt > rates.above_tokens
        amount = Decimal(0)
        counts = (tokens.input, tokens.output, tokens.cache_read, tokens.cache_write)
        for count, rate, rate_above in zip(counts, rates.per_million, rates.above, strict=True):
            if above and rate_above is not None:
                rate = rate_above
            if rate is None:
                if count:
                    return Estimate(None, CostStatus.UNKNOWN)
                continue
            amount += Decimal(count) * rate / _MILLION
        if rates.per_request is not None:
            amount += rates.per_request
        return Estimate(amount, CostStatus.ESTIMATED)

    def _rates(self, route: _Route) -> Rates | None:
        if route.provider == "openrouter":
            return self._openrouter_rates(route.model)
        model = route.model.lower()
        table = _table()
        found = table.get((route.provider, model))
        if found is None and (normalized := _normalized(route.provider, model)) != model:
            found = table.get((route.provider, normalized))
        return found or self._models_dev_rates(route)

    def _openrouter_rates(self, model: str) -> Rates | None:
        if self._openrouter is None:
            self._openrouter = _read_json(self._home / "cache" / "openrouter_model_metadata.json")
        entry = self._openrouter.get(model)
        found = entry.get("pricing") if isinstance(entry, dict) else None
        if not isinstance(found, dict):
            return None
        pricing: Mapping[str, object] = found
        refused: set[str] = set()

        def rate(*keys: str) -> Decimal | None:
            raw = next((pricing.get(k) for k in keys if pricing.get(k)), pricing.get(keys[-1]))
            value = _decimal(raw)
            if value is not None and (not value.is_finite() or value < 0):  # "-1": the price varies
                refused.add(keys[0])
                return None
            return value

        def per_million(*keys: str) -> Decimal | None:
            value = rate(*keys)
            return None if value is None else value * _MILLION

        prompt, completion, request = per_million("prompt"), per_million("completion"), rate("request")
        if "request" in refused or (prompt is None and completion is None and request is None):
            return None
        return Rates((prompt, completion, per_million("cache_read", "cached_prompt", "input_cache_read"),
                      per_million("cache_write", "cache_creation", "input_cache_write")), per_request=request)

    def _models_dev_rates(self, route: _Route) -> Rates | None:
        domain = _DIRECT_DOMAINS.get(route.provider)
        if not domain or not route.model:
            return None
        if route.base_url:
            parts = urlsplit(route.base_url if "://" in route.base_url else f"//{route.base_url}")
            try:
                port = parts.port or {"https": 443, "http": 80}.get(parts.scheme.lower(), 0)
            except ValueError:
                return None
            if parts.scheme.lower() != "https" or port != 443 or not _on(route.base_url, domain):
                return None
        if self._models_dev is None:
            self._models_dev = _read_json(self._home / "models_dev_cache.json")
        provider = self._models_dev.get(route.provider)
        models = provider.get("models") if isinstance(provider, dict) else None
        entry = _catalog_entry(models, route.provider, route.model) if isinstance(models, dict) else None
        cost = entry.get("cost") if entry is not None else None
        if not isinstance(cost, dict):
            return None
        inp, out = (_decimal(_number(cost.get(k) or 0)) or Decimal(0) for k in ("input", "output"))
        if inp <= 0 and out <= 0:
            return None
        read, write = (_decimal(_number(cost[k])) if cost.get(k) is not None else None
                       for k in ("cache_read", "cache_write"))
        return Rates((inp, out, read, write))


def _number(raw: object) -> float | None:
    """A catalog price as models.dev's reader takes it (a float), or None when it is not a number."""
    try:
        return float(raw) if isinstance(raw, (int, float, str)) else None
    except ValueError:
        return None


def _catalog_entry(models: Mapping[str, object], provider: str, model: str) -> Mapping[str, object] | None:
    """models.dev's row for *model*: exact, then case-insensitive, then (Anthropic) its bare and
    hyphenated forms."""
    names = [model]
    if provider == "anthropic":
        bare = model.split("/", 1)[1] if model.lower().startswith("anthropic/") else model
        if bare.lower().startswith("claude-"):
            names += [alt for alt in dict.fromkeys((bare, _DOTTED.sub(r"\1-\2", bare))) if alt != model]
    for name in names:
        found = models.get(name)
        if isinstance(found, dict):
            return found
        lowered = name.lower()
        found = next((v for k, v in models.items() if k.lower() == lowered and isinstance(v, dict)), None)
        if found is not None:
            return found
    return None


def cost_label(amount: Decimal) -> str:
    """`$0.00` for nothing; below a cent four places (`~$0.0046`), and `~$<0.0001` rather than a
    label that reads as zero (#79220); otherwise cents (`~$1.23`)."""
    if amount == 0:
        return "$0.00"
    if amount < Decimal("0.01"):
        label = f"~${amount:.4f}"
        return label if label != "~$0.0000" else "~$<0.0001"
    return f"~${amount:.2f}"
