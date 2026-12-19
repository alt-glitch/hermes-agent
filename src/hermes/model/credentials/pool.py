"""The credential pool: several keys or logins for one provider, picked by a strategy and benched
when the provider refuses them.

Rows come from three places: environment keys (`<VAR>` and its numbered siblings `<VAR>_2`, ...,
stored as `env:<VAR>` references without the secret), keys and logins added with `hermes auth add`
(`manual`, `manual:<flow>`), and the provider's own sign-in (`device_code`, a mirror of the
`providers.<id>` login that `oauth.refresh` keeps in step).

A `Pool` is a read cache over the store. It never writes its rows back: a status change is one
per-row operation (`Mark`, `Reset`, `Remove`, `Use`) applied by `AuthStore.apply` to the row the
store holds at that moment, so the last acknowledged change to a row is what the file says whichever
process made it (POOL-STATE-MERGE). Use counts are kept in memory and flushed as `Use(n)` deltas:
on every `flush_every`-th pick, together with any status change this view makes, and on `close`.
"""

import dataclasses
import enum
import random
import secrets
import time
from collections import Counter
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from typing import Any, TypeGuard

from hermes.core.endpoint import Endpoint
from hermes.core.secret import Secret
from hermes.model.credentials.store import (
    AuthSnapshot,
    AuthStore,
    PoolRow,
    RowChange,
    RowId,
    RowStatus,
    fingerprint,
    pool_rows,
)
from hermes.model.provider_table import Provider

# Seconds a benched row rests when the provider names no reset time (`main`: agent/credential_pool.py).
TTL_401 = 5 * 60
TTL_DEFAULT = 60 * 60
TTL_SOLE = 60                          # a throttle on the only usable row: retry soon, there is no other
TRANSIENT_STEPS = (30, 2 * 60, 5 * 60)  # repeated throttles on one key back off in steps
TRANSIENT_STREAK_RESET = 15 * 60
TERMINAL_REASONS = frozenset({"token_invalidated", "token_revoked", "invalid_token", "invalid_grant",
                              "unauthorized_client", "refresh_token_reused"})
STATUS_FIELDS = ("last_status", "last_status_at", "last_error_code", "last_error_reason", "last_error_message",
                 "last_error_reset_at")


class Strategy(enum.StrEnum):
    FILL_FIRST = "fill_first"
    ROUND_ROBIN = "round_robin"
    RANDOM = "random"
    LEAST_USED = "least_used"

    @classmethod
    def from_config(cls, config: Mapping[str, object], provider: str) -> Strategy:
        """`credential_pool_strategies.<provider>`; anything else is fill_first, as before."""
        section = config.get("credential_pool_strategies")
        value = str(section.get(provider) or "").strip().lower() if isinstance(section, Mapping) else ""
        return cls(value) if value in cls.__members__.values() else cls.FILL_FIRST


MODEL_WINDOW_CAP = 8 * 86400   # a week plus a day of slack for a provider's reset time
USAGE_WINDOW_CAP = 32 * 86400  # some plans have a monthly allowance
ENTITLEMENT_TTL = 365 * 86400


class CooldownKind(enum.StrEnum):
    ENTITLEMENT = "entitlement"
    WINDOW = "window"          # the provider said when the limit resets
    QUOTA = "quota"            # an allowance is spent: the long bench
    TRANSIENT = "transient"    # a throttle that names nothing: a short, growing backoff


@dataclass(frozen=True, slots=True)
class Failure:
    """Why a provider refused a row, as the error table classified it. `reason` is the provider's
    error code (`invalid_grant`, ...); `failure_reason` the classifier's verdict (`billing`,
    `rate_limit`, ...); `quota` says the text names a spent allowance."""

    status: int | None
    reason: str = ""
    message: str = ""
    failure_reason: str = ""
    reset_at: float | None = None
    quota: bool = False

    def kind(self) -> CooldownKind | None:
        if self.reset_at is not None:
            return CooldownKind.WINDOW
        if self.failure_reason == "billing_unverified":
            return None
        if self.status == 402 or self.failure_reason in ("billing", "usage_window"):
            return CooldownKind.QUOTA
        if self.status != 429 and self.failure_reason not in ("rate_limit", "overloaded"):
            return None
        return CooldownKind.QUOTA if self.quota else CooldownKind.TRANSIENT

    def model_scoped(self, provider: str) -> bool:
        if self.failure_reason in ("model_entitlement", "usage_window"):
            return True
        return provider == "anthropic" and self.status == 429 and self.failure_reason not in (
            "billing", "billing_unverified")

    def terminal(self) -> bool:
        return self.status == 401 and self.reason.strip().lower() in TERMINAL_REASONS


def _transient_ttl(strikes: int, sole: bool) -> float:
    brief = TRANSIENT_STEPS[min(max(strikes, 1), len(TRANSIENT_STEPS)) - 1]
    return min(brief, TTL_SOLE) if sole else brief


def _ttl(row: PoolRow, sole: bool) -> float:
    if row.error_code == 401:
        return TTL_401
    if row.cooldown_kind == CooldownKind.TRANSIENT:
        return _transient_ttl(row.transient_strikes, sole)
    if row.failure_reason == "billing_unverified" and row.error_code != 402:
        return TTL_SOLE
    billing = row.error_code == 402 or row.failure_reason == "billing"
    return TTL_SOLE if sole and not billing else TTL_DEFAULT


def cooldown_until(row: PoolRow, *, sole: bool = False) -> float | None:
    """When an exhausted row may be tried again: the provider's reset time, else the bench length."""
    if row.status is not RowStatus.EXHAUSTED:
        return None
    if row.reset_at is not None:
        return row.reset_at
    return row.status_at + _ttl(row, sole) if row.status_at else None


def _instant(value: object) -> TypeGuard[int | float]:
    return isinstance(value, int | float) and not isinstance(value, bool) and 0 < value < 1e12


def model_windows(row: PoolRow, now: float) -> Iterator[tuple[str, float]]:
    """Future per-model reset instants. These entries are epoch seconds on disk."""
    held = row.raw.get("model_cooldowns")
    if isinstance(held, Mapping):
        for model, until in held.items():
            if _instant(until) and until > now:
                yield model, until


def model_reset(row: PoolRow, now: float, model: str = "") -> float | None:
    """An unknown model respects all active windows, but never a model entitlement restriction.
    Older rows with no recorded kind used a year for entitlement and at most a month for a window."""
    kinds = row.raw.get("model_cooldown_kinds")
    latest = None
    for name, until in model_windows(row, now):
        if model:
            if name == model:
                return until
            continue
        kind = kinds.get(name) if isinstance(kinds, Mapping) else None
        if kind == CooldownKind.ENTITLEMENT or (kind not in CooldownKind.__members__.values()
                                                and until - now > USAGE_WINDOW_CAP):
            continue
        latest = max(latest or until, until)
    return latest


def _redacted(text: str, row: Mapping[str, object]) -> str:
    # Providers echo the refused key back; the message lands in auth.json.
    for name in ("access_token", "refresh_token", "agent_key"):
        value = row.get(name)
        if isinstance(value, str) and len(value) >= 8:
            text = text.replace(value, "***")
    return text


# Per-row operations ---------------------------------------------------------------------------


def _strike(row: dict[str, object], now: float) -> int:
    last, strikes = row.get("transient_at"), row.get("transient_strikes")
    count = 1
    if _instant(last) and type(strikes) is int and strikes > 0 and now - last <= TRANSIENT_STREAK_RESET:
        count += strikes
    row.update(transient_strikes=count, transient_at=now)
    return count


@dataclass(frozen=True, slots=True)
class Mark:
    """Apply a refusal to the same key under lock. A peer may have rotated it mid-request."""

    failure: Failure
    original: PoolRow | None = None
    model: str = ""
    sole: bool = False

    def __call__(self, row: dict[str, object], now: float) -> bool:
        held = self.original
        if held is not None:
            if any(row.get(k) != held.raw.get(k) for k in ("source", "access_token", "secret_fingerprint")):
                return True
            if held.source.startswith("env:") and held.secret_fingerprint \
                    and held.secret_fingerprint != fingerprint(held.secret.reveal()):
                return True
        if self.model:
            return self._mark_model(row, now)
        failure = self.failure
        dead = row.get("last_status") == RowStatus.DEAD or failure.terminal()
        kind = failure.kind()
        row.update(last_status=str(RowStatus.DEAD if dead else RowStatus.EXHAUSTED), last_status_at=now,
                   last_error_code=failure.status, last_error_reason=_redacted(failure.reason, row) or None,
                   last_error_message=_redacted(failure.message, row) or None, last_error_reset_at=failure.reset_at)
        for name, value in (("failure_reason", failure.failure_reason), ("cooldown_kind", kind and str(kind))):
            if value:
                row[name] = value
            else:
                row.pop(name, None)
        if kind is CooldownKind.TRANSIENT:
            _strike(row, now)
        return True

    def _mark_model(self, row: dict[str, object], now: float) -> bool:
        """Keep a peer's longer window and every other model."""
        kind = self.failure.kind() or CooldownKind.WINDOW
        if self.failure.failure_reason == "model_entitlement":
            kind, until = CooldownKind.ENTITLEMENT, now + ENTITLEMENT_TTL
        elif kind is CooldownKind.TRANSIENT:
            until = now + _transient_ttl(_strike(row, now), self.sole)
        else:
            cap = USAGE_WINDOW_CAP if self.failure.failure_reason == "usage_window" else MODEL_WINDOW_CAP
            until = min(now + cap, self.failure.reset_at or (now + (TTL_SOLE if self.sole else TTL_DEFAULT)))
        windows, kinds = row.get("model_cooldowns"), row.get("model_cooldown_kinds")
        windows = windows if isinstance(windows, dict) else {}
        kinds = kinds if isinstance(kinds, dict) else {}
        previous = windows.get(self.model)
        if _instant(previous) and previous >= until:
            return True
        row["model_cooldowns"] = {**windows, self.model: until}
        row["model_cooldown_kinds"] = {**kinds, self.model: str(kind)}
        return True


@dataclass(frozen=True, slots=True)
class Revived:
    """A row whose refusal a refresh just cured: `ok`, no error kept (`main` marks a refreshed row so)."""

    def __call__(self, row: dict[str, Any], now: float) -> bool:
        row.update(dict.fromkeys(STATUS_FIELDS), last_status=str(RowStatus.OK))
        return True


@dataclass(frozen=True, slots=True)
class Lapsed:
    """A bench whose time has passed reads `ok` again (`main`'s selection saves it so). Only the bench
    *judged* lapsed: a row benched anew or cleared since is left as it is."""

    judged: PoolRow

    def __call__(self, row: dict[str, Any], now: float) -> bool:
        if all(row.get(k) == self.judged.raw.get(k) for k in STATUS_FIELDS):
            row.update(dict.fromkeys(STATUS_FIELDS), last_status=str(RowStatus.OK))
        return True


@dataclass(frozen=True, slots=True)
class Reset:
    """`hermes auth reset`: clear the row's status; `status_cleared_at` tells `main`'s merge the
    reset is newer than any cooldown it holds."""

    def __call__(self, row: dict[str, Any], now: float) -> bool:
        row.update(dict.fromkeys(STATUS_FIELDS), status_cleared_at=now)
        for name in ("failure_reason", "model_cooldowns", "model_cooldown_kinds"):  # `main` drops a None map
            row.pop(name, None)
        return True


@dataclass(frozen=True, slots=True)
class Remove:
    def __call__(self, row: dict[str, Any], now: float) -> bool:
        return False


@dataclass(frozen=True, slots=True)
class Use:
    """Add *count* picks to the row's use counter (a delta: two processes' flushes add up)."""

    count: int
    priority: int | None = None

    def __call__(self, row: dict[str, Any], now: float) -> bool:
        if self.count:
            current = row.get("request_count")
            row["request_count"] = (current if isinstance(current, int) else 0) + self.count
        if self.priority is not None:
            row["priority"] = self.priority
        return True


# Seeding --------------------------------------------------------------------------------------


def env_names(keys: tuple[str, ...], environ: Mapping[str, str], rows: tuple[PoolRow, ...] = ()) -> list[str]:
    """Each key variable, its numbered siblings up to the first unset one, then any `env:` row's own."""
    names = list(keys)
    for base in keys:
        n = 2
        while environ.get(f"{base}_{n}", "").strip():
            names.append(f"{base}_{n}")
            n += 1
    names += [r.source[4:] for r in rows if r.source.startswith("env:") and r.source[4:] not in names]
    return names


def hydrate(row: PoolRow, snapshot: AuthSnapshot, environ: Mapping[str, str]) -> PoolRow:
    """The row with the secret it refers to: `env:VAR` reads the environment (a variable that now
    holds another key than the one the row's status was earned by starts clean), a `device_code`
    row reads its provider's one login."""
    # A guest has a separate inference host and token exchange. Neither a
    # persisted row nor its live mirror may enter ordinary key rotation.
    if row.provider == "nous" and row.raw.get("auth_method") == "anonymous":
        return row.with_secret(Secret(""))
    if row.source.startswith("env:"):
        value = environ.get(row.source[4:], "").strip()
        if value and row.secret_fingerprint and fingerprint(value) != row.secret_fingerprint:
            return dataclasses.replace(row, secret=Secret(value), status=None, status_at=None, reset_at=None,
                                       raw={**row.raw, "model_cooldowns": {}, "model_cooldown_kinds": {}})
        return row.with_secret(Secret(value))
    if row.source == "device_code":
        state = snapshot.provider_state(row.provider) or {}
        if row.provider == "nous" and state.get("auth_method") == "anonymous":
            return row.with_secret(Secret(""))
        # The Codex login's mirror stores its canonical URL. The owner's
        # configured override follows that login on every fresh selection
        # (main pool_row_route_override), never a borrowing profile's override.
        if row.provider == "openai-codex" and not snapshot.borrows(row.provider, row.id) and not snapshot.borrows(
                row.provider):
            override = environ.get("HERMES_CODEX_BASE_URL", "").strip()
            if override:
                row = dataclasses.replace(row, base_url=override)
        tokens = state.get("tokens")
        token = tokens.get("access_token") if isinstance(tokens, Mapping) else state.get("access_token")
        return row.with_secret(Secret(token.strip() if isinstance(token, str) else ""))
    return row


def _seed_changes(provider: str, keys: tuple[str, ...], base_url: str, environ: Mapping[str, str]
                  ) -> Callable[[dict[str, Any]], bool]:
    def seed(document: dict[str, Any]) -> bool:
        rows = pool_rows(document, provider)
        suppressed_section = document.get("suppressed_sources")
        suppressed = suppressed_section.get(provider, ()) if isinstance(suppressed_section, dict) else ()
        by_source = {r.get("source"): r for r in rows if isinstance(r, dict)}
        added = False
        for name in env_names(keys, environ):
            value, source = environ.get(name, "").strip(), f"env:{name}"
            if not value or source in suppressed:
                continue
            row = by_source.get(source)
            if row is None:
                priority = max((r.get("priority", 0) for r in rows if isinstance(r, dict)), default=-1) + 1
                rows.append({"id": secrets.token_hex(3), "label": name, "auth_type": "api_key",
                             "priority": priority, "source": source, "base_url": base_url,
                             "request_count": 0, "secret_fingerprint": fingerprint(value)})
                added = True
            elif row.get("secret_fingerprint") != fingerprint(value):
                # A rotated key starts clean: the old key's bench is not the new key's.
                row.update(dict.fromkeys(STATUS_FIELDS), secret_fingerprint=fingerprint(value))
                row.pop("model_cooldowns", None)
                row.pop("model_cooldown_kinds", None)
                added = True
        return added

    return seed


# The pool view --------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Binding:
    """The origins a provider's own keys may be sent to: its endpoint, the override the user set in
    its `base_url_env`, and any https host it names as its own."""

    origins: frozenset[tuple[str, str, int]] = frozenset()
    hosts: tuple[str, ...] = ()

    @classmethod
    def of(cls, provider: Provider, environ: Mapping[str, str]) -> Binding:
        urls = (provider.base_url, environ.get(provider.base_url_env, "") if provider.base_url_env else "")
        origins = set()
        for url in urls:
            try:
                origins.add(Endpoint.parse(url.strip()).origin)
            except ValueError:
                continue
        return cls(frozenset(origins), provider.hosts)

    def allows(self, endpoint: Endpoint) -> bool:
        return endpoint.origin in self.origins or (endpoint.scheme == "https" and any(
            endpoint.host == host or endpoint.host.endswith("." + host) for host in self.hosts))


def serves(row: PoolRow, endpoint: Endpoint | None, binding: Binding) -> bool:
    """CRED-ENDPOINT-BINDING: a key added for an endpoint goes to that origin only, never following
    the provider to a new host (`main` f31621bf0a). An environment key, and a row added without an
    endpoint, follow the provider wherever the user's own settings point it."""
    if endpoint is None:
        return True
    if not row.base_url or row.source.startswith("env:"):
        return binding.allows(endpoint)
    try:
        return Endpoint.parse(row.base_url).origin == endpoint.origin
    except ValueError:
        return False


def usable(rows: tuple[PoolRow, ...], endpoint: Endpoint | None, binding: Binding, now: float,
           model: str = "") -> list[PoolRow]:
    """Rows with a secret, not dead, not cooling down, that may be sent to *endpoint*, in order."""
    live = [r for r in rows if r.secret and r.status is not RowStatus.DEAD]
    sole = len(live) == 1
    return [r for r in live if serves(r, endpoint, binding) and model_reset(r, now, model) is None
            and not ((until := cooldown_until(r, sole=sole)) is not None and now < until)]


class Pool:
    """One process's view of one provider's rows. Not thread-safe; give each thread its own view."""

    def __init__(self, store: AuthStore, provider: str, environ: Mapping[str, str], *,
                 strategy: Strategy = Strategy.FILL_FIRST, binding: Binding | None = None,
                 clock: Callable[[], float] = time.time, rng: random.Random | None = None,
                 flush_every: int = 16) -> None:
        self.store, self.provider, self.environ, self.strategy = store, provider, environ, strategy
        self.binding, self.clock, self.flush_every = binding or Binding(), clock, flush_every
        self.rng = rng or random.Random()
        self._pending: Counter[RowId] = Counter()
        self._last: RowId | None = None
        self.rows: tuple[PoolRow, ...] = ()
        self.reload()

    def __enter__(self) -> Pool:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def reload(self) -> None:
        snapshot = self.store.read()
        self.rows = tuple(hydrate(r, snapshot, self.environ) for r in snapshot.rows(self.provider))

    def seed(self, keys: tuple[str, ...], base_url: str) -> bool:
        """Give each environment key a row (no secret on disk), so its bench is shared; idempotent."""
        changed = self.store.transact(_seed_changes(self.provider, keys, base_url, self.environ), now=self.clock())
        self.reload()
        return changed

    def available(self, endpoint: Endpoint | None = None, *, model: str = "") -> list[PoolRow]:
        return usable(self.rows, endpoint, self.binding, self.clock(), model)

    def _pick(self, candidates: list[PoolRow]) -> PoolRow:
        if self.strategy is Strategy.RANDOM:
            return self.rng.choice(candidates)
        if self.strategy is Strategy.LEAST_USED:
            return min(candidates, key=lambda r: (r.request_count + self._pending[r.id], r.priority))
        if self.strategy is Strategy.ROUND_ROBIN and self._last is not None:
            order = [r.id for r in self.rows]
            start = order.index(self._last) if self._last in order else -1
            return min(candidates, key=lambda r: (order.index(r.id) - start - 1) % len(order))
        return candidates[0]

    def _count(self, row: PoolRow) -> PoolRow:
        self._pending[row.id] += 1
        self._last = row.id
        if self._pending.total() >= self.flush_every:
            self.flush()
        return row

    def _lift_lapsed(self, model: str) -> bool:
        """Save every bench whose time has passed as `ok`, as `main`'s selection does before it picks
        (`_available_entries(clear_expired=True)`): the store then says the row may be used again.
        A row cooling down for *model* alone keeps its state. True when any row was cleared."""
        now = self.clock()
        sole = sum(r.status is not RowStatus.DEAD for r in self.rows) <= 1
        lapsed = [r for r in self.rows if r.status is RowStatus.EXHAUSTED and (r.secret or r.is_oauth)
                  and model_reset(r, now, model) is None
                  and ((until := cooldown_until(r, sole=sole)) is None or now >= until)]
        if lapsed:
            self._commit([(r.id, Lapsed(r)) for r in lapsed])
        return bool(lapsed)

    def select(self, endpoint: Endpoint | None = None, *, model: str = "", exclude: Secret | None = None
               ) -> PoolRow | None:
        self._lift_lapsed(model)
        candidates = [row for row in self.available(endpoint, model=model) if row.secret != exclude]
        return self._count(self._pick(candidates)) if candidates else None

    def reserve[T](self, endpoint: Endpoint, model: str, project: Callable[[AuthSnapshot, PoolRow], T | None],
                   *, exclude: Secret | None = None) -> tuple[PoolRow, T] | None:
        """Pick for a fresh runtime, where a later batch would race other conversations.

        Read, choose and record in one lock. The projection checks the grant in that same
        snapshot without refreshing or making requests. Borrowed rows stay in memory.
        """
        with self.store.lock():
            snapshot = self.store.read()
            self.rows = tuple(hydrate(row, snapshot, self.environ) for row in snapshot.rows(self.provider))
            if self._lift_lapsed(model):
                snapshot = self.store.read()
            available = self.available(endpoint, model=model)
            ready = [(row, value) for row in available if row.secret != exclude
                     and (value := project(snapshot, row)) is not None]
            if not ready:
                return None
            chosen = self._pick([row for row, _ in ready])
            if snapshot.borrows(self.provider, chosen.id):
                self._last = chosen.id
            else:
                self._record(chosen, rotate=self.strategy is Strategy.ROUND_ROBIN and len(ready) > 1)
            return next(pair for pair in ready if pair[0] is chosen)

    def _record(self, chosen: PoolRow, *, rotate: bool) -> None:
        if not rotate:
            self.store.apply(self.provider, chosen.id, Use(1), now=self.clock())
            return
        order = [row for row in self.rows if row.id != chosen.id] + [chosen]
        changes: list[tuple[RowId, RowChange]] = [
            (row.id, Use(int(row.id == chosen.id), priority))
            for priority, row in enumerate(order) if row.id == chosen.id or row.priority != priority]
        self.store.apply_many(self.provider, changes, now=self.clock())

    def rotation(self, endpoint: Endpoint | None = None, *, model: str = "") -> Iterator[PoolRow]:
        """The rows to try for one request, best first, each at most once. The caller marks a row
        that fails before taking the next; a row benched meanwhile is not offered."""
        self._lift_lapsed(model)
        tried: set[RowId] = set()
        while candidates := [r for r in self.available(endpoint, model=model) if r.id not in tried]:
            row = self._pick(candidates)
            tried.add(row.id)
            yield self._count(row)

    def _commit(self, changes: list[tuple[RowId, Any]]) -> dict[RowId, PoolRow | None]:
        uses = [(row_id, Use(n)) for row_id, n in self._pending.items() if n]
        self._pending.clear()
        done = self.store.apply_many(self.provider, uses + changes, now=self.clock())
        self.reload()
        return done

    def flush(self) -> None:
        if self._pending:
            self._commit([])

    close = flush

    def mark(self, row_id: RowId, failure: Failure, *, model: str = "") -> PoolRow | None:
        """Bench *row_id* and every row holding the same key. None if the row is gone."""
        row = next((r for r in self.rows if r.id == row_id), None)
        if row is None:  # An id added by another process since this pool was loaded.
            self.reload()
            row = next((r for r in self.rows if r.id == row_id), None)
            if row is None:
                return None
        scope = model if failure.model_scoped(self.provider) else ""
        sole = sum(r.status is not RowStatus.DEAD for r in self.rows) <= 1
        return self._commit([(r.id, Mark(failure, r, scope, sole)) for r in self.rows
                             if r.id == row_id or (r.secret and r.secret == row.secret)]).get(row_id)

    def revive(self, row_id: RowId) -> PoolRow | None:
        return self._commit([(row_id, Revived())]).get(row_id)

    def reset(self, row_id: RowId) -> PoolRow | None:
        return self._commit([(row_id, Reset())]).get(row_id)

    def remove(self, row_id: RowId) -> PoolRow | None:
        """Drop the row for good; a seeded source is also suppressed so the next seed leaves it out."""
        row = next((r for r in self.rows if r.id == row_id), None)

        def drop(document: dict[str, Any]) -> bool:
            rows = pool_rows(document, self.provider)
            kept = [r for r in rows if not (isinstance(r, dict) and r.get("id") == row_id)]
            if len(kept) == len(rows):
                return False
            rows[:] = kept
            if row and (row.source.startswith("env:") or row.source == "device_code"):
                section = document.setdefault("suppressed_sources", {})
                listed = section.setdefault(self.provider, [])
                if row.source not in listed:
                    listed.append(row.source)
            return True

        removed = self.store.transact(drop, now=self.clock())
        self.reload()
        return row if removed else None

    def add(self, secret: str, *, label: str = "", source: str = "manual", auth_type: str = "api_key",
            base_url: str = "", refresh_token: str = "", extra: Mapping[str, object] | None = None) -> PoolRow:
        """`hermes auth add`: a new row at the end of the order."""
        row_id = secrets.token_hex(3)

        def append(document: dict[str, Any]) -> None:
            rows = pool_rows(document, self.provider)
            priority = max((r.get("priority", 0) for r in rows if isinstance(r, dict)), default=-1) + 1
            row: dict[str, Any] = {"id": row_id, "label": label or f"{auth_type.replace('_', '-')}-{len(rows) + 1}",
                                   "auth_type": auth_type, "priority": priority, "source": source,
                                   "access_token": secret, "base_url": base_url or None, "request_count": 0,
                                   **(extra or {})}
            if refresh_token:
                row["refresh_token"] = refresh_token
            rows.append({k: v for k, v in row.items() if v is not None})

        self.store.transact(append, now=self.clock())
        self.reload()
        return next(r for r in self.rows if r.id == row_id)
