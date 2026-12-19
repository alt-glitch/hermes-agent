"""Fallback chains and side-task routes, read from config into `RouteRequest`s.

`fallback_chain(config)` is the ordered list of routes to try after the main one fails with a
reason whose ladder says FALLBACK: `fallback_providers` first, then the legacy `fallback_model`,
the same route never twice. `chain_entries(config)` is that chain as the declared entries it is made
of (what `hermes fallback` shows and writes back). `scoped_chain` is the chain of a route owner that may pin its own
primary (a subagent, a cron job). `auxiliary_request` is the route of a side task (`auxiliary.<task>`).
"""

import dataclasses
from collections.abc import Mapping
from typing import Any

from hermes.core.endpoint import ProviderId
from hermes.core.scalars import parse_bool
from hermes.model.provider_table import Catalog, catalog
from hermes.model.reasoning import parse_reasoning
from hermes.model.routing import RouteRequest
from hermes.model.types import Purpose

KEYS = ("fallback_providers", "fallback_model")


def _mapping(value: Any) -> Mapping[str, object]:
    return value if isinstance(value, Mapping) else {}


def _blank(entry: Any) -> bool:
    return entry is None or entry == {} or (isinstance(entry, str) and not entry.strip())


def _declared(key: str, raw: Any) -> list[tuple[str, Any]]:
    """Entries with their config location: a lone mapping is one entry, a list many."""
    if not isinstance(raw, list):
        return [] if _blank(raw) else [(key, raw)]
    return [(f"{key}[{index}]", entry) for index, entry in enumerate(raw) if not _blank(entry)]


def _problem(where: str, entry: Any) -> str | None:
    """Why an entry is unusable, naming its place and field, never its values (it may hold a key)."""
    if not isinstance(entry, Mapping):
        kind = "a string" if isinstance(entry, str) else f"a {type(entry).__name__}"
        return f"{where}: {kind}, not a {{provider, model}} mapping"
    missing = [key for key in ("provider", "model") if not str(entry.get(key) or "").strip()]
    return f"{where}: missing {' and '.join(repr(k) for k in missing)}" if missing else None


def dropped_entries(config: Mapping[str, object]) -> list[str]:
    """Declared entries the chain leaves out, and why (for `hermes fallback` and warnings)."""
    return [problem for key in KEYS for where, entry in _declared(key, config.get(key))
            if (problem := _problem(where, entry)) is not None]


def _identity(entry: Mapping[str, object]) -> tuple[str, str, str]:
    try:
        provider = str(ProviderId.parse(str(entry.get("provider") or "").strip()))
    except ValueError:
        provider = ""
    base_url = str(entry.get("base_url") or "").strip().rstrip("/").lower()
    return provider, str(entry.get("model") or "").strip().lower(), base_url


def _entry_key(entry: Mapping[str, object], environ: Mapping[str, str]) -> str:
    """An inline key, else the variable `key_env` (or `api_key_env`) names."""
    if inline := str(entry.get("api_key") or "").strip():
        return inline
    variable = str(entry.get("key_env") or entry.get("api_key_env") or "").strip()
    return environ.get(variable, "").strip() if variable else ""


def _request(entry: Mapping[str, object], agent: Mapping[str, object], environ: Mapping[str, str],
             config: Mapping[str, object]) -> RouteRequest:
    section = {**entry, "model": str(entry.get("model") or "").strip(),
               "base_url": str(entry.get("base_url") or "").strip().rstrip("/")}
    return RouteRequest.from_section(section, agent, api_key=_entry_key(entry, environ), config=config)


def chain_entries(config: Mapping[str, object], *,
                  raw: Mapping[str, object] | None = None) -> tuple[dict[str, object], ...]:
    """The declared entries the chain is made of, in order, each a fresh copy with `provider` and `model`
    stripped and a `base_url` without surrounding blanks or a trailing slash; every other field as written.
    Supply the matching raw config to preserve interpolation references when editing a chain. Deduplication
    and validity always refer to effective values, so the one-based menu positions stay aligned.
    """
    seen: set[tuple[str, str, str]] = set()
    chain: list[dict[str, object]] = []
    originals = {where: entry for key in KEYS for where, entry in _declared(key, raw.get(key))} if raw else {}
    for key in KEYS:
        for where, entry in _declared(key, config.get(key)):
            if not isinstance(entry, Mapping) or _problem(where, entry) is not None:
                continue
            if (identity := _identity(entry)) in seen:
                continue
            seen.add(identity)
            if raw is not None:
                entry = originals.get(where)
                if not isinstance(entry, Mapping):
                    raise ValueError("Cannot edit a fallback entry supplied by a configuration reference.")
            kept = {str(k): v for k, v in entry.items()}
            kept.update(provider=str(entry.get("provider")).strip(), model=str(entry.get("model")).strip())
            base_url = entry.get("base_url")
            if isinstance(base_url, str) and base_url.strip().rstrip("/"):
                kept["base_url"] = base_url.strip().rstrip("/")
            chain.append(kept)
    return tuple(chain)


def fallback_chain(config: Mapping[str, object], environ: Mapping[str, str]) -> tuple[RouteRequest, ...]:
    agent = _mapping(config.get("agent"))
    return tuple(_request(entry, agent, environ, config) for entry in chain_entries(config))


def scoped_chain(inherited: tuple[RouteRequest, ...], declared: Any, *, pinned: bool,
                 environ: Mapping[str, str]) -> tuple[RouteRequest, ...]:
    """A pinned owner never borrows the inherited chain (its operator chose that route); an unpinned one
    inherits it when it declares none. An explicit empty list turns fallback off either way."""
    default = () if pinned else inherited
    if declared is None:
        return default
    if declared == []:
        return ()
    own = fallback_chain({"fallback_providers": declared}, environ)
    return own or default


def auxiliary_request(config: Mapping[str, object], task: str, main: RouteRequest, *,
                      table: Catalog | None = None) -> RouteRequest:
    """The route of side task *task*, as `main` picks it (`agent/auxiliary_client.py`): `auxiliary.<task>`
    names a provider (its model, else that provider's side-task model, else the conversation's), or
    follows the conversation ("auto", "main" or nothing) with the conversation's own model. Only titles
    may opt into the provider's side-task model (`prefer_fast_model`; `main` asks the provider's live
    catalog first, this build takes the table's model). *table* is the provider table the route resolves
    against (the profile's plugin providers included); the shipped one when None."""
    section = _mapping(_mapping(config.get("auxiliary")).get(task))
    provider = str(section.get("provider") or "").strip().lower()
    reasoning = parse_reasoning(section.get("reasoning_effort"))
    model = str(section.get("model") or "").strip()
    if provider and provider not in ("auto", "main"):
        own = RouteRequest.from_section(section, None, purpose=Purpose.AUXILIARY, task=task, config=config)
        return dataclasses.replace(own, reasoning=reasoning, model=model or _aux_model(provider, table) or main.model)
    if not model and task in _FAST_MODEL_TASKS and parse_bool(section.get("prefer_fast_model")) \
            and main.provider.strip().lower() not in ("", "auto"):
        model = _aux_model(main.provider, table)
    return dataclasses.replace(main, model=model or main.model, reasoning=reasoning, purpose=Purpose.AUXILIARY,
                               task=task, config=config, base_url=str(section.get("base_url") or main.base_url).strip())


_FAST_MODEL_TASKS = frozenset({"title_generation"})


def _aux_model(provider: str, table: Catalog | None) -> str:
    if not provider.strip():
        return ""
    table = table or catalog()
    row = table.providers.get(table.canonical(str(ProviderId.parse(provider))))
    return row.aux_model if row else ""
