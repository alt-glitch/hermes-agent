"""Which providers `hermes auth` knows, by the names users type, and the custom endpoints of a config.

The rows are the provider table's (`providers.toml`), less the two `main` no longer signs in to in
its core (Gemini left for a plugin in 009e20cfc1; `custom` is a pool family, not a provider).
OpenRouter is a pool and an OAuth (PKCE) target but not an auth-store provider, as in `main`.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from typing import Any

from hermes.model.provider_table import Provider, catalog

NOT_AUTH = frozenset({"custom", "gemini", "openrouter"})
# Names `main`'s auth table spells differently from the provider table.
NAMES = {"meta-ai": "Meta Model API"}
ALIASES = {
    "or": "openrouter",
    "open-router": "openrouter",
    "grok-oauth": "xai-oauth",
    "x-ai-oauth": "xai-oauth",
    "xai-grok-oauth": "xai-oauth",
}
CUSTOM_PREFIX = "custom:"


def auth_row(provider: str) -> Provider | None:
    """The provider-table row of a provider `hermes auth` knows (OpenRouter included)."""
    if provider in NOT_AUTH and provider != "openrouter":
        return None
    return catalog().providers.get(provider)


def auth_ids() -> tuple[str, ...]:
    """Every auth-store provider id, in table order."""
    return tuple(p for p in catalog().providers if p not in NOT_AUTH)


def is_known(provider: str) -> bool:
    return provider in auth_ids()


def display_name(provider: str) -> str:
    row = auth_row(provider) if provider != "openrouter" else None
    return NAMES.get(provider) or (row.display if row else provider)


def custom_pool_name(name: str) -> str:
    return name.strip().lower().replace(" ", "-")


def custom_entries(config: Mapping[str, Any]) -> Iterator[Mapping[str, Any]]:
    """`custom_providers:` entries that have a name, in file order."""
    listed = config.get("custom_providers")
    for entry in listed if isinstance(listed, list) else ():
        if isinstance(entry, Mapping) and isinstance(entry.get("name"), str) and entry["name"].strip():
            yield entry


def custom_entry(pool_key: str, config: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """The `custom_providers` entry a `custom:<name>` pool belongs to."""
    if not pool_key.startswith(CUSTOM_PREFIX):
        return None
    suffix = pool_key[len(CUSTOM_PREFIX) :]
    return next((e for e in custom_entries(config) if custom_pool_name(e["name"]) == suffix), None)


def builtin_id(typed: str) -> str | None:
    """The built-in provider a (lowercased) name spells, or None."""
    candidate = ALIASES.get(typed, typed)
    return candidate if candidate == "openrouter" or is_known(candidate) else None


def normalize(typed: str, config: Mapping[str, Any]) -> str:
    """What `main` keys a typed provider under: a built-in id first, then a custom endpoint's pool."""
    name = (typed or "").strip().lower()
    if found := builtin_id(name):
        return found
    custom = name.replace(" ", "-")
    if custom.startswith(CUSTOM_PREFIX):
        return custom
    for entry in custom_entries(config):
        if custom_pool_name(entry["name"]) == custom:
            return CUSTOM_PREFIX + custom
    return name


def custom_twin(typed: str, config: Mapping[str, Any]) -> str | None:
    """The custom pool a typed name would mean if a built-in of that name did not shadow it."""
    name = (typed or "").strip().lower()
    if not builtin_id(name):
        return None
    custom = name.replace(" ", "-")
    return next((CUSTOM_PREFIX + custom for e in custom_entries(config) if custom_pool_name(e["name"]) == custom), None)


def strategy(config: Mapping[str, Any], provider: str) -> str:
    section = config.get("credential_pool_strategies")
    value = str(section.get(provider) or "").strip().lower() if isinstance(section, Mapping) else ""
    return value if value in ("fill_first", "round_robin", "random", "least_used") else "fill_first"
