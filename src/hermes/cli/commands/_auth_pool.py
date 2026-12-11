"""What every `hermes auth` handler works with: the profile's store and sources, the provider the user
typed, the pool as `auth list` shows it, and the per-row changes the commands make.

A change is one locked read-modify-write of `auth.json` (`AuthStore.transact`) on the rows the
file holds at that moment; nothing is written back from an earlier read.
"""

from __future__ import annotations

import math
import secrets
import sys
import time
from argparse import Namespace
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

from hermes.model.credentials import providers as known
from hermes.model.credentials import seed
from hermes.model.credentials.pool import cooldown_until
from hermes.model.credentials.store import AuthStore, PoolRow, RowStatus, pool_rows

if TYPE_CHECKING:
    from hermes.cli.context import Context

Args = Namespace | SimpleNamespace  # argparse's answer, or one a menu builds
ADOPT_NOTICE = (
    "External CLI logins (Codex CLI, Claude Code) are not adopted: auth.adopt_external_logins is false. "
    "Hermes uses only its own logins; run `hermes auth add <provider>` to add one."
)
EXTERNAL_LOGIN_PROVIDERS = frozenset({"anthropic", "openai-codex"})
FREE_TIER = (
    "Nous · free tier · nous/welcome",
    "Run `hermes auth upgrade` to sign in with a Nous account, or /login inside a chat.",
)


class Exit(Exception):
    """End the command: *message* on stderr (when given) and exit *code*, as `SystemExit(str)` does."""

    def __init__(self, message: str = "", code: int = 1) -> None:
        super().__init__(message)
        self.message, self.code = message, code


@dataclass(frozen=True, slots=True)
class Auth:
    store: AuthStore
    sources: seed.Sources
    home: Path
    root: Path

    @property
    def config(self) -> Mapping[str, Any]:
        return self.sources.config


def open_auth(ctx: Context) -> Auth:
    from hermes.cli.commands import _config_read

    profile = _config_read.load(ctx)
    ctx.home.mkdir()  # the store's lock lives beside it; `main` makes the home on every start
    user_home = ctx.environ.get("HOME") or str(Path.home())
    sources = seed.Sources(profile.env, profile.config, ctx.home.path, Path(user_home))
    return Auth(AuthStore.at(ctx.home.path), sources, ctx.home.path, ctx.home.root)


def run(body: Callable[[], int | None]) -> int:
    try:
        return body() or 0
    except Exit as done:
        if done.message:
            sys.stdout.flush()
            sys.stderr.write(done.message + "\n")
        return done.code


# The provider the user typed ------------------------------------------------------------------


def stored_keys(auth: Auth) -> list[str]:
    pool = auth.store.read().data.get("credential_pool")
    return [k for k, rows in pool.items() if isinstance(rows, tuple) and rows] if isinstance(pool, Mapping) else []


def typed(auth: Auth, raw: str, *, listed: bool = False) -> str:
    """The pool a typed provider names (with *listed*, an exact stored pool first), noting on stderr
    when a built-in shadows a custom endpoint of the same name."""
    wanted = (raw or "").strip()
    target = known.normalize(wanted, auth.config)
    if listed:
        target = next((k for k in stored_keys(auth) if k.casefold() == wanted.casefold()), target)
    twin = known.custom_twin(wanted, auth.config)
    if twin and target not in (twin, ""):
        sys.stderr.write(
            f'note: "{wanted}" is the built-in {target} provider; use {twin} for the custom provider '
            f"of the same name.\n"
        )
    return target


def unknown_provider(auth: Auth, provider: str) -> Exit:
    import difflib

    names = {*known.auth_ids(), "openrouter", *(e["name"].strip() for e in known.custom_entries(auth.config))}
    close = difflib.get_close_matches(provider, sorted(names), n=3, cutoff=0.5)
    hint = f" Did you mean {', '.join(close)}?" if close else ""
    return Exit(
        f"Unknown provider '{provider}'.{hint} Run `hermes auth` to see the provider list, or "
        "`hermes model` to pick one interactively."
    )


def is_known_pool(auth: Auth, provider: str) -> bool:
    return (known.is_known(provider) or provider == "openrouter" or provider.startswith(known.CUSTOM_PREFIX)
            or plugin_pool(auth, provider))


def plugin_pool(auth: Auth, provider: str) -> bool:
    """Whether an enabled plugin of the profile declares *provider* (its pool is managed like any other)."""
    from hermes.core.home import Home
    from hermes.plugins import signin

    return bool(provider) and signin.provider(Home.at(auth.home), auth.sources.environ, provider) is not None


# The pool as the commands show it -------------------------------------------------------------


def load(auth: Auth, provider: str) -> list[PoolRow]:
    rows = seed.load(auth.store, provider, auth.sources)
    return sorted(rows, key=lambda r: r.priority)


def auth_type(row: PoolRow) -> str:
    if row.provider == "anthropic" and row.secret.startswith("sk-ant-oat"):
        return "oauth"
    return row.auth_type


def model_cooldowns(row: PoolRow, now: float) -> list[tuple[str, float]]:
    held = row.raw.get("model_cooldowns")
    found = [
        (str(m), float(u) - now)
        for m, u in (held.items() if isinstance(held, Mapping) else ())
        if isinstance(u, int | float) and not isinstance(u, bool) and u > now
    ]
    return sorted(found, key=lambda item: item[1])


def _blocking_cooldown(row: PoolRow, now: float) -> bool:
    kinds = row.raw.get("model_cooldown_kinds")
    kinds = kinds if isinstance(kinds, Mapping) else {}
    return any(kinds.get(model) != "entitlement" for model, _ in model_cooldowns(row, now))


def peek(rows: list[PoolRow], now: float) -> PoolRow | None:
    """The row a fresh pool would hand out first (`main`'s `peek` with no current row)."""
    sole = sum(1 for r in rows if r.status is not RowStatus.DEAD) <= 1
    for row in rows:
        if auth_type(row) == "api_key" and not row.secret:
            continue
        if row.status is RowStatus.DEAD or _blocking_cooldown(row, now):
            continue
        until = cooldown_until(row, sole=sole)
        if until is not None and now < until:
            continue
        if auth_type(row) == "oauth" and not row.secret.strip():
            continue
        return row
    return None


def format_wait(seconds: float) -> str:
    remaining = max(0, math.ceil(seconds))
    minutes, secs = divmod(remaining, 60)
    hours, minutes = divmod(minutes, 60)
    days, hours = divmod(hours, 24)
    parts = [(days, "d"), (hours, "h"), (minutes, "m"), (secs, "s")]
    first = next(i for i, (value, _) in enumerate(parts) if value or i == 3)
    return " ".join(f"{value}{unit}" for value, unit in parts[first : first + 2])


_CLASSES = (
    (
        "rate-limited",
        True,
        {429},
        ("rate_limit", "usage_limit", "quota", "exhausted"),
        ("rate limit", "usage limit", "quota", "too many requests"),
    ),
    (
        "auth failed",
        False,
        {401, 403},
        ("invalid_token", "invalid_grant", "unauthorized", "forbidden", "auth"),
        ("unauthorized", "forbidden", "expired", "revoked", "invalid token", "authentication"),
    ),
)


def format_status(row: PoolRow, now: float) -> str:
    reason = str(row.raw.get("last_error_reason") or "").strip()
    if row.status is RowStatus.DEAD:
        return f" signed out{f' {reason}' if reason else ''} (left rotation; sign in again)"
    if row.status is not RowStatus.EXHAUSTED:
        return ""
    message = str(row.raw.get("last_error_message") or "").strip().lower()
    label, window = next(
        (
            (name, w)
            for name, w, codes, reasons, texts in _CLASSES
            if row.error_code in codes or any(t in reason.lower() for t in reasons) or any(t in message for t in texts)
        ),
        ("exhausted", True),
    )
    code = f" ({row.error_code})" if row.error_code else ""
    head = f" {label}{f' {reason}' if reason else ''}{code}"
    if not window:
        return f"{head} (re-auth may be required)"
    until = cooldown_until(row)
    if until is None:
        return head
    remaining = max(0, math.ceil(until - now))
    return f"{head} (ready to retry)" if remaining <= 0 else f"{head} ({format_wait(remaining)} left)"


def display_source(source: str) -> str:
    return source.split(":", 1)[1] if source.startswith("manual:") else source


def resolve_target(rows: list[PoolRow], target: Any) -> tuple[int | None, PoolRow | None, str | None]:
    """Entry id, then a 1-based index for a digit target, then a unique exact label."""
    raw = str(target or "").strip()
    if not raw:
        return None, None, "No credential target provided."
    for index, row in enumerate(rows, start=1):
        if row.id == raw:
            return index, row, None
    labelled = [
        (i, r) for i, r in enumerate(rows, start=1) if str(r.raw.get("label") or "").strip().lower() == raw.lower()
    ]
    if raw.isdecimal():
        try:
            index = int(raw)
        except ValueError:
            index = None
        if index is not None:
            if 1 <= index <= len(rows):
                return index, rows[index - 1], None
            if labelled:
                return (
                    None,
                    None,
                    (
                        f'No credential #{index}. A credential is labelled "{raw}"; a digit target always '
                        "means the numbered position, so address it by entry id (see `hermes auth list`)."
                    ),
                )
            return None, None, f"No credential #{index}."
    if len(labelled) == 1:
        return labelled[0][0], labelled[0][1], None
    if labelled:
        return None, None, f'Ambiguous credential label "{raw}". Use the numeric index or entry id instead.'
    return None, None, f'No credential matching "{raw}".'


def target_or_exit(rows: list[PoolRow], target: Any, provider: str) -> tuple[int, PoolRow]:
    index, row, error = resolve_target(rows, target)
    if row is None or index is None:
        raise Exit(f"{error} Provider: {provider}.")
    return index, row


# Row changes ----------------------------------------------------------------------------------


def _sorted_rows(document: dict[str, Any], provider: str) -> list[Any]:
    """The provider's stored rows in priority order; a pool that is not stored reads as a detached
    empty list (a change to it writes nothing)."""
    pool = document.get("credential_pool")
    if not (isinstance(pool, dict) and isinstance(pool.get(provider), list)):
        return []
    rows = pool_rows(document, provider)
    rows.sort(key=lambda r: r.get("priority", 0) if isinstance(r, dict) else 0)
    return rows


def remove_row(auth: Auth, provider: str, row_id: str) -> bool:
    def change(document: dict[str, Any]) -> bool:
        rows = _sorted_rows(document, provider)
        kept = [r for r in rows if not (isinstance(r, dict) and r.get("id") == row_id)]
        if len(kept) == len(rows):
            return False
        for priority, row in enumerate(kept):
            row["priority"] = priority
        rows[:] = [seed.ordered(r) for r in kept]
        return True

    return auth.store.transact(change)


def move_row(auth: Auth, provider: str, row_id: str, priority: int) -> PoolRow | None:
    def change(document: dict[str, Any]) -> None:
        rows = _sorted_rows(document, provider)
        entry = next((r for r in rows if isinstance(r, dict) and r.get("id") == row_id), None)
        if entry is None:
            return
        others = [r for r in rows if r is not entry]
        others.insert(max(0, min(priority, len(others))), entry)
        for position, row in enumerate(others):
            row["priority"] = position
        if provider == "anthropic":
            seed.anthropic_order(others)
        rows[:] = sorted(others, key=lambda r: r.get("priority", 0))

    auth.store.transact(change)
    return next((r for r in load(auth, provider) if r.id == row_id), None)


def reset_rows(auth: Auth, provider: str, row_ids: set[str] | None) -> list[str]:
    """Clear the status of the named rows (every row with a status when None); returns their ids."""
    now = time.time()

    def change(document: dict[str, Any]) -> list[str]:
        cleared = []
        for row in _sorted_rows(document, provider):
            if not isinstance(row, dict):
                continue
            stale = any(
                row.get(k)
                for k in ("last_status", "last_status_at", "last_error_code", "failure_reason", "model_cooldowns")
            )
            if (row_ids is None and stale) or (row_ids is not None and row.get("id") in row_ids):
                row.update(dict.fromkeys(seed.STATUS_KEYS), status_cleared_at=now)
                for key in ("model_cooldowns", "model_cooldown_kinds", "failure_reason"):
                    row.pop(key, None)
                cleared.append(str(row.get("id")))
        return cleared

    return auth.store.transact(change)


def add_row(auth: Auth, provider: str, fields: Mapping[str, Any]) -> tuple[PoolRow, int]:
    """Append a row; returns it and the pool's size after the add."""
    row_id = secrets.token_hex(3)

    def change(document: dict[str, Any]) -> None:
        rows = pool_rows(document, provider)
        rows.sort(key=lambda r: r.get("priority", 0) if isinstance(r, dict) else 0)
        priority = max((r.get("priority", 0) for r in rows if isinstance(r, dict)), default=-1) + 1
        row = {"id": row_id, **{k: v for k, v in fields.items() if k != "id"}, "priority": priority}
        row.setdefault("access_token", "")
        for key in seed.STATUS_KEYS:
            row.setdefault(key, None)
        row.setdefault("request_count", 0)
        rows.append(
            seed.disk_row(
                provider, seed.ordered({k: v for k, v in row.items() if v is not None or k in seed.STATUS_KEYS})
            )
        )

    auth.store.transact(change)
    # Counted as stored: in a profile, a row added beside the root's single-use rows is its pool's only one.
    held = auth.store.read().rows(provider)
    size = len(held)
    added = next((r for r in held if r.id == row_id), None)
    if added is None:
        raise Exit(
            f"The {provider} credential was not saved: {auth.store.path} does not contain it after the write, "
            "so nothing was added. Check that the file is writable, then run the command again."
        )
    return added, size


def unsuppress(auth: Auth, provider: str) -> None:
    def change(document: dict[str, Any]) -> None:
        section = document.get("suppressed_sources")
        if isinstance(section, dict) and provider in section:
            del section[provider]

    auth.store.transact(change)


def suppress(auth: Auth, provider: str, source: str) -> None:
    def change(document: dict[str, Any]) -> None:
        section = document.setdefault("suppressed_sources", {})
        listed = section.setdefault(provider, [])
        if source not in listed:
            listed.append(source)

    auth.store.transact(change)
