"""A named profile and the root it lives under: what the profile borrows from the root's `auth.json`,
and which file each write to a borrowed sign-in lands in.

A named profile (`<root>/profiles/<name>`) reads the root's store for every provider its own store has
nothing for (`main` 33bf5f6292): a login (`providers.<id>`) the profile lacks is the root's, and a pool
(`credential_pool.<id>`) with no rows of the profile's own is the root's. `active_provider` and
`suppressed_sources` are the profile's own alone (`main` 5300727a08). `layered` builds that view as one
document; every read and every write of a profile's store goes through it.

`split` sends a changed view back to the two files, by `main`'s rules:

- A borrowed login that changed is a sign-in made in the profile: the profile's own from then on
  (`main` keeps a fresh login out of the root it was borrowing). One deleted in the profile (a logout)
  leaves the root's untouched (`main` 214291fce7). A *refresh* never comes here: `oauth.refresh` runs
  a borrowed grant (a login, or a row of a borrowed pool) on the root's store, so the rotated pair and
  the intent record land where every profile reads them (`main` #48415; `main` copies a refreshed row
  of a borrowed pool that is not single-use into the profile, which would hide a crashed refresh's
  intent from the other profiles).
- A borrowed pool of a single-use provider (`SINGLE_USE`; and, for writes, such a pool whenever the
  profile has no rows of its own) is the root's: a changed row is merged into the root's row, never
  copied, since a copy would fork the single-use refresh token (`main` #100339). The root keeps the
  rows it has (a removal in the profile does not reach it, as in `main`); a row the user added in the
  profile (`manual`, `manual:<flow>`) is the profile's own; a row seeded from a source is not kept.
- A borrowed pool of any other provider that changed becomes the profile's own copy, as `main` writes
  it; a change of use counts alone writes nothing (`main` writes counts only with a status change).
"""

import copy
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

# `main`: hermes_cli/auth_oauth_grants.py SINGLE_USE_REFRESH_POOL_PROVIDERS.
SINGLE_USE = frozenset({"anthropic", "openai-codex", "xai-oauth", "nous"})
COUNTERS = ("request_count", "row_version")


@dataclass(frozen=True, slots=True)
class Lent:
    """What a profile's view holds from the root: the login ids and the pool ids it borrows."""

    logins: frozenset[str] = frozenset()
    pools: frozenset[str] = frozenset()


NOTHING_LENT = Lent()


def _section(document: Mapping[str, object], key: str) -> Mapping[str, object]:
    value = document.get(key)
    return value if isinstance(value, Mapping) else {}


def has_rows(document: Mapping[str, object], provider: str) -> bool:
    rows = _section(document, "credential_pool").get(provider)
    return isinstance(rows, list | tuple) and bool(rows)


def lends_login(own: Mapping[str, object], lender: Mapping[str, object], provider: str) -> bool:
    return not isinstance(_section(own, "providers").get(provider), Mapping) and isinstance(
        _section(lender, "providers").get(provider), Mapping)


def lends_pool(own: Mapping[str, object], lender: Mapping[str, object], provider: str) -> bool:
    """The rows a profile's pool reads are the root's (none of its own, the root's not empty)."""
    return not has_rows(own, provider) and has_rows(lender, provider)


def holds_root_rows(own: Mapping[str, object], provider: str) -> bool:
    """Writes to *provider*'s pool go to the root's rows: a single-use pool the profile owns no row of."""
    return provider in SINGLE_USE and not has_rows(own, provider)


def layered(own: dict[str, Any], lender: Mapping[str, object]) -> tuple[dict[str, Any], Lent]:
    """The profile's document with every login and pool it borrows put in, as copies."""
    view = copy.deepcopy(own)
    providers = view.get("providers")
    if not isinstance(providers, dict):
        providers = view["providers"] = {}
    logins = {p for p in _section(lender, "providers") if lends_login(own, lender, p)}
    for provider in logins:
        providers[provider] = copy.deepcopy(_section(lender, "providers")[provider])
    pools = {p for p in _section(lender, "credential_pool") if lends_pool(own, lender, p)}
    if pools:
        pool = view.get("credential_pool")
        if not isinstance(pool, dict):
            pool = view["credential_pool"] = {}
        for provider in pools:
            pool[provider] = copy.deepcopy(_section(lender, "credential_pool")[provider])
    return view, Lent(frozenset(logins), frozenset(pools))


def _counters_only(rows: Any, lent: Any) -> bool:
    if not isinstance(rows, list) or not isinstance(lent, list) or len(rows) != len(lent):
        return False

    def plain(row: Any) -> Any:
        return {k: v for k, v in row.items() if k not in COUNTERS} if isinstance(row, dict) else row

    return all(plain(a) == plain(b) for a, b in zip(rows, lent, strict=True))


def _manual(row: Any) -> bool:
    source = str(row.get("source") or "").strip().lower() if isinstance(row, dict) else ""
    return source == "manual" or source.startswith("manual:")


def _merge_into_root(rows: list[Any], root: dict[str, Any], provider: str) -> list[Any]:
    """Update the root's rows from *rows* by id (update only); returns the rows the profile keeps."""
    pool = root.get("credential_pool")
    held = pool.get(provider) if isinstance(pool, dict) else None
    held = held if isinstance(held, list) else []
    index = {r.get("id"): i for i, r in enumerate(held) if isinstance(r, dict) and r.get("id")}
    kept = []
    for row in rows:
        at = index.get(row.get("id")) if isinstance(row, dict) else None
        if at is not None:
            held[at] = row
        elif _manual(row):
            kept.append(row)
    return kept


def _restore(pool: dict[str, Any], own: Mapping[str, object], provider: str) -> None:
    """Put back what the profile's own file held for *provider* (an empty list, or nothing)."""
    held = _section(own, "credential_pool")
    if provider in held:
        pool[provider] = copy.deepcopy(held[provider])
    else:
        del pool[provider]


def split(view: dict[str, Any], own: Mapping[str, object], lender: Mapping[str, object], lent: Lent
          ) -> tuple[dict[str, Any], dict[str, Any]]:
    """(the profile's document, the root's) after a change to *view* (consumed)."""
    root = copy.deepcopy(dict(lender))
    providers = view["providers"]
    for provider in lent.logins:
        if provider in providers and providers[provider] == _section(lender, "providers")[provider]:
            del providers[provider]
    pool = view.get("credential_pool")
    if isinstance(pool, dict):
        for provider in list(pool):
            if has_rows(own, provider):
                continue
            rows, before = pool[provider], _section(lender, "credential_pool").get(provider)
            if provider in lent.pools and (rows == before or _counters_only(rows, before)) \
                    and not holds_root_rows(own, provider):
                _restore(pool, own, provider)
            elif holds_root_rows(own, provider) and isinstance(rows, list):
                kept = _merge_into_root(rows, root, provider)
                if kept:
                    pool[provider] = kept
                else:
                    _restore(pool, own, provider)
        if not pool and "credential_pool" not in own:
            del view["credential_pool"]
    return view, root


def without_rotating_grants(document: dict[str, Any]) -> dict[str, bool]:
    """Filter a private copy of a source store before a new agent receives it.

    Never load another profile's plugins to classify their tokens. Treat unknown OAuth
    grants as single-use. A Nous row containing only an agent key is safe to copy.
    An anonymous login owns a transferable identity even without a refresh token.
    For each provider whose grant was omitted, report whether another pool row remains.
    """
    from hermes.model.credentials.providers import is_known

    def guest(row: object) -> bool:
        if not isinstance(row, Mapping):
            return False
        return any(isinstance(part, Mapping) and (
            str(part.get("auth_method") or "").strip().lower() == "anonymous" or bool(part.get("anon_token"))
        ) for part in (row, row.get("tokens")))

    guest_login = guest(_section(document, "providers").get("nous"))

    def rotating(provider: str, row: Any, *, pool: bool) -> bool:
        if not isinstance(row, dict) or (provider not in SINGLE_USE and is_known(provider)):
            return False
        tokens = row.get("tokens")
        pair = tokens if isinstance(tokens, dict) else row
        if pair.get("refresh_token") or row.get("refresh_token"):
            return True
        if provider == "nous":
            mirror = pool and guest_login and row.get("source") == "device_code" and bool(pair.get("access_token"))
            return guest(row) or mirror
        return ((pool and str(row.get("auth_type", "")).strip().lower() == "oauth")
                or str(pair.get("access_token", "")).startswith("sk-ant-oat"))

    removed = set()
    providers = document.get("providers")
    if isinstance(providers, dict):
        for key, block in list(providers.items()):
            if rotating(key, block, pool=False):
                del providers[key]
                removed.add(key)
    pools = document.get("credential_pool")
    if isinstance(pools, dict):
        for key, entries in list(pools.items()):
            if isinstance(entries, list):
                kept = [entry for entry in entries if not rotating(key, entry, pool=True)]
                if len(kept) == len(entries):
                    continue
                removed.add(key)
                if kept:
                    pools[key] = kept
                else:
                    del pools[key]
    return {key: has_rows(document, key) for key in removed}
