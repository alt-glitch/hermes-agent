"""`auth.json`: the credential store as users have it on disk, read once into frozen types.

The file (`HERMES_HOME/auth.json`, mode 0600) holds `version` (1), `providers.<id>` (one login per
provider: OAuth tokens and their metadata), `active_provider`, `credential_pool.<provider>` (a list of
rows), `suppressed_sources.<provider>` (seeded sources the user removed) and `updated_at`. Every writer
takes the kernel lock on `auth.lock` beside it, the same lock `main` takes, so the two programs never
interleave a read-modify-write.

A write never starts from a snapshot. `AuthStore.transact` re-reads the file under the lock, lets one
change edit the parsed document in place and writes it back in one atomic replace; a pool row is
changed field by field (`AuthStore.apply`), so whatever a field the change does not name holds, from
`main` or from a newer version of Hermes, survives untouched.

A named profile's store has a lender, the root's store (`lending`): its reads see the root's logins and
pools it has none of, and its writes hold the profile's lock, then the root's (`main`'s order), and
land in whichever of the two files `lending.split` names.
"""

import dataclasses
import enum
import hashlib
import json
import os
import stat
from collections.abc import Callable, Generator, Mapping
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from types import MappingProxyType
from typing import Any, NewType, Protocol, TypeVar

from hermes.core.fs import MISSING, Corrupt, CorruptFile, FileLock, decode_text, read_json, write_secret
from hermes.core.secret import Secret
from hermes.core.units import Seconds, seconds
from hermes.model.credentials.lending import NOTHING_LENT, Lent, has_rows, layered, lends_login, split

T = TypeVar("T")
STORE_VERSION = 1
LOCK_TIMEOUT = seconds(15.0)


class RowStatus(enum.StrEnum):
    OK = "ok"
    EXHAUSTED = "exhausted"     # cooling down; usable again after its reset time
    DEAD = "dead"               # refused for good (revoked, refresh spent): only a new sign-in clears it


def epoch(value: Any) -> float | None:
    """Seconds since the epoch from what the store holds: seconds, milliseconds, or ISO-8601 text."""
    if isinstance(value, bool) or value is None or value == "":
        return None
    if isinstance(value, int | float):
        number = float(value)
    elif isinstance(value, str):
        text = value.strip()
        try:
            number = float(text)
        except ValueError:
            try:
                parsed = datetime.fromisoformat(text.removesuffix("Z") + ("+00:00" if text.endswith("Z") else ""))
            except ValueError:
                return None
            return (parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)).timestamp()
    else:
        return None
    if number <= 0:
        return None
    return number / 1000.0 if number > 1e12 else number


def iso_now(now: float) -> str:
    return datetime.fromtimestamp(now, UTC).isoformat()


def fingerprint(secret: str) -> str:
    """The non-reversible tag `main` stores in place of a borrowed secret (`sha256:<16 hex>`)."""
    return "sha256:" + hashlib.sha256(secret.encode("utf-8", "surrogatepass")).hexdigest()[:16]


def _freeze(value: Any) -> Any:
    if isinstance(value, dict):
        return MappingProxyType({k: _freeze(v) for k, v in value.items()})
    if isinstance(value, list):
        return tuple(_freeze(v) for v in value)
    return value


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _int(value: Any, default: int = 0) -> int:
    return int(value) if isinstance(value, int | float) and not isinstance(value, bool) else default


RowId = NewType("RowId", str)
"""A `credential_pool.<provider>[].id`: which row of one provider's pool (`main` writes six hex digits; any
non-blank text a file holds is kept as it is)."""


class InvalidRowId(ValueError):
    """Text that cannot name a pool row."""


def row_id(text: object) -> RowId:
    """A pool row's id as a file or a command line holds it; refuses a blank or one with surrounding space."""
    if not isinstance(text, str) or not text or text != text.strip():
        raise InvalidRowId(f"not a pool row id: {text!r}")
    return RowId(text)


@dataclass(frozen=True, slots=True)
class PoolRow:
    """One `credential_pool.<provider>[]` row. `secret` is what goes on the wire: the row's own token,
    or, for a row that stores only a reference (`env:VAR`, a `device_code` mirror), the value it
    refers to, filled in by whoever built the view."""

    provider: str
    id: RowId
    label: str
    source: str
    auth_type: str
    priority: int
    secret: Secret
    refresh_token: str = field(default="", repr=False)
    base_url: str = ""
    status: RowStatus | None = None
    status_at: float | None = None
    error_code: int | None = None
    error_reason: str = ""
    reset_at: float | None = None
    cleared_at: float | None = None
    failure_reason: str = ""
    cooldown_kind: str = ""
    transient_strikes: int = 0
    request_count: int = 0
    version: int = 0
    secret_fingerprint: str = ""
    raw: Mapping[str, object] = field(default_factory=dict, repr=False, compare=False)

    @property
    def is_oauth(self) -> bool:
        return self.auth_type == "oauth"

    @property
    def owned_oauth(self) -> bool:
        return _owned_oauth(self.raw)

    def with_secret(self, secret: Secret) -> PoolRow:
        return dataclasses.replace(self, secret=secret)


def parse_row(provider: str, raw: Mapping[str, object]) -> PoolRow | None:
    found = raw.get("id")
    if not isinstance(found, str) or not found.strip():
        return None
    held = RowId(found.strip())    # the reader of the file is this id's boundary: no second check
    status = raw.get("last_status")
    code = raw.get("last_error_code")
    return PoolRow(
        provider=provider, id=held, label=_text(raw.get("label")) or _text(raw.get("source")) or provider,
        source=_text(raw.get("source")) or "manual", auth_type=_text(raw.get("auth_type")) or "api_key",
        priority=_int(raw.get("priority")), secret=Secret(_text(raw.get("access_token"))),
        refresh_token=_text(raw.get("refresh_token")), base_url=_text(raw.get("base_url")),
        status=RowStatus(status) if status in RowStatus.__members__.values() else None,
        status_at=epoch(raw.get("last_status_at")), error_code=code if isinstance(code, int) else None,
        error_reason=_text(raw.get("last_error_reason")), reset_at=epoch(raw.get("last_error_reset_at")),
        cleared_at=epoch(raw.get("status_cleared_at")), failure_reason=_text(raw.get("failure_reason")),
        cooldown_kind=_text(raw.get("cooldown_kind")), transient_strikes=_int(raw.get("transient_strikes")),
        request_count=_int(raw.get("request_count")), version=_int(raw.get("row_version")),
        secret_fingerprint=_text(raw.get("secret_fingerprint")), raw=raw)


@dataclass(frozen=True, slots=True)
class AuthSnapshot:
    """The store at one moment, immutable. `corrupt`: the file exists but does not decode; readers
    see an empty store and every writer refuses (`CorruptFile`) rather than replace it."""

    data: Mapping[str, object] = field(default_factory=dict, repr=False)
    pools: Mapping[str, tuple[PoolRow, ...]] = field(default_factory=dict, repr=False)
    corrupt: bool = False
    lent: Lent = NOTHING_LENT          # what a profile's view holds from the root's store
    lender: Path | None = None         # the root's home, for a named profile

    @classmethod
    def parse(cls, document: Mapping[str, object], *, corrupt: bool = False, lent: Lent = NOTHING_LENT,
              lender: Path | None = None) -> AuthSnapshot:
        frozen = _freeze(normalized(dict(document)))
        pool = frozen.get("credential_pool")
        pools: dict[str, tuple[PoolRow, ...]] = {}
        for provider, rows in (pool.items() if isinstance(pool, Mapping) else ()):
            parsed = (parse_row(provider, r) for r in rows if isinstance(r, Mapping)) if isinstance(rows, tuple) else ()
            pools[provider] = tuple(sorted((r for r in parsed if r), key=lambda r: r.priority))
        return cls(frozen, MappingProxyType(pools), corrupt, lent, lender)

    def borrows(self, provider: str, row_id: RowId | None = None) -> bool:
        """The login (*row_id* None) or the pool row is the root's, read through the profile."""
        return provider in (self.lent.logins if row_id is None else self.lent.pools)

    def provider_state(self, provider: str) -> Mapping[str, object] | None:
        providers = self.data.get("providers")
        state = providers.get(provider) if isinstance(providers, Mapping) else None
        return state if isinstance(state, Mapping) else None

    def rows(self, provider: str) -> tuple[PoolRow, ...]:
        return self.pools.get(provider, ())

    def suppressed(self, provider: str) -> frozenset[str]:
        section = self.data.get("suppressed_sources")
        listed = section.get(provider) if isinstance(section, Mapping) else None
        return frozenset(map(str, listed)) if isinstance(listed, tuple | Mapping) else frozenset()

    @property
    def active_provider(self) -> str | None:
        value = self.data.get("active_provider")
        return value if isinstance(value, str) and value else None


def normalized(document: dict[str, Any]) -> dict[str, Any]:
    """The v1 shape of whatever decoded, in `main`'s key order (`_load_auth_store`): a store with a
    `providers` or `credential_pool` section keeps its order (a missing `providers` is appended); a
    pre-v1 `systems` file becomes `version, providers, active_provider`; anything else starts as
    `main`'s empty store `{"version": 1, "providers": {}}`. Unknown top-level keys are kept (after
    those), where `main` would drop them. `version` is not added here: `_write` sets it in place, as
    `main`'s save does, so a file without one gains it last."""
    if isinstance(document.get("providers"), dict) or isinstance(document.get("credential_pool"), dict):
        document.setdefault("providers", {})
        return document
    systems = document.get("systems")
    rest = {k: v for k, v in document.items() if k not in ("version", "providers", "systems", "active_provider")}
    if isinstance(systems, dict):
        providers = {"nous": systems["nous_portal"]} if "nous_portal" in systems else {}
        return {"version": STORE_VERSION, "providers": providers, "active_provider": "nous" if providers else None,
                **rest}
    return {"version": STORE_VERSION, "providers": {}, **rest}


def render(document: Mapping[str, object]) -> str:
    """The bytes `main`'s `atomic_json_write` gives: two-space indent, UTF-8 as is, no final newline;
    a lone surrogate (a non-UTF-8 path that was decoded) falls back to ASCII escapes for the file."""
    text = json.dumps(document, indent=2, ensure_ascii=False)
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return json.dumps(document, indent=2, ensure_ascii=True)
    return text


class RowChange(Protocol):
    """A per-row operation: edit *row* in place (or return False to delete it)."""

    def __call__(self, row: dict[str, Any], now: float) -> bool: ...


def pool_rows(document: dict[str, Any], provider: str) -> list[Any]:
    pool = document.get("credential_pool")
    if not isinstance(pool, dict):
        pool = document["credential_pool"] = {}
    rows = pool.get(provider)
    if not isinstance(rows, list):
        rows = pool[provider] = []
    return rows


def tidy_pool(document: dict[str, Any], provider: str, before: Mapping[str, object]) -> None:
    """Undo the empty list (and section) `pool_rows` made when nothing was put in it, so reading a
    pool that has no rows never writes the file. *before*: `{"section": bool, "rows": bool}` as found."""
    pool = document.get("credential_pool")
    if not isinstance(pool, dict) or pool.get(provider) or before["rows"]:
        return
    pool.pop(provider, None)
    if not pool and not before["section"]:
        del document["credential_pool"]


def pool_shape(document: Mapping[str, object], provider: str) -> dict[str, bool]:
    pool = document.get("credential_pool")
    return {"section": isinstance(pool, dict), "rows": isinstance(pool, dict) and isinstance(pool.get(provider), list)}


def _owned_oauth(row: object) -> bool:
    if not isinstance(row, Mapping) or row.get("auth_type") != "oauth":
        return False
    source = str(row.get("source") or "")
    return source != "claude_code" and not source.startswith("env:")


class AuthStore:
    """One `auth.json` and its lock (and, for a named profile, the root's store it borrows from).
    Reads take no lock (every write is an atomic replace); each write is one locked re-read, change
    and replace."""

    def __init__(self, path: str | os.PathLike[str], *, lock_timeout: Seconds = LOCK_TIMEOUT,
                 lender: AuthStore | None = None) -> None:
        self.path = Path(path)
        self.lock_timeout = lock_timeout
        self.lender = lender

    @classmethod
    def at(cls, home: str | os.PathLike[str]) -> AuthStore:
        """The store of *home*; a named profile's (`<root>/profiles/<name>`) borrows from the root's."""
        from hermes.core.home import Home

        found = Home.at(os.path.abspath(home))
        lender = None if found.profile.is_default else cls(found.root / "auth.json")
        return cls(Path(home) / "auth.json", lender=lender)

    def copy_logins(self, staging: Path) -> dict[str, bool]:
        """Take a local snapshot, excluding borrowed credentials and rotating grants.
        The source is read once and never opened for writing. Retain the source bytes when
        no grant was removed; otherwise publish a new versioned, timestamped store.
        """
        from hermes.model.credentials.lending import without_rotating_grants

        info = self.path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError("expected a private regular login file")
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(self.path, flags), "rb") as handle:
            opened = os.fstat(handle.fileno())
            if not os.path.samestat(info, opened) or opened.st_nlink != 1 or not stat.S_ISREG(opened.st_mode):
                raise ValueError("login store changed during copy")
            raw = handle.read()
        def unambiguous(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
            obj = dict(pairs)
            if len(obj) != len(pairs):  # copying the original bytes would also carry hidden grants
                raise ValueError("ambiguous login store")
            return obj

        try:
            value = json.loads(decode_text(raw, strict=True, newlines=False), object_pairs_hook=unambiguous)
        except (ValueError, RecursionError):
            raise ValueError("unreadable login store") from None
        if not isinstance(value, dict):
            raise ValueError("unreadable login store")
        document = normalized(value)
        omitted = without_rotating_grants(document)
        target = staging / "auth.json"
        if omitted:
            AuthStore(target)._write(document, None)
        else:
            write_secret(target, raw)
        return omitted

    def clear_login(self, provider: str, *, oauth_only: bool = False) -> bool:
        """Forget only the current profile's login. Reading the local document under its lock also
        handles a root credential becoming visible between listing the accounts and signing out."""
        def change(document: dict[str, Any]) -> bool:
            cleared = False
            providers, pool = document.get("providers"), document.get("credential_pool")
            if isinstance(providers, dict) and provider in providers:
                del providers[provider]
                cleared = True
            if isinstance(pool, dict) and provider in pool:
                rows = pool[provider]
                kept = []
                if oauth_only and isinstance(rows, list):
                    if provider == "openrouter":
                        kept = [r for r in rows if not isinstance(r, dict)
                                or r.get("source") != "manual:openrouter_pkce"]
                    else:
                        kept = [r for r in rows if not _owned_oauth(r)]
                if not kept:
                    del pool[provider]
                    cleared = True
                elif kept != rows:
                    pool[provider] = kept
                    cleared = True
                if kept:
                    return cleared
            if document.get("active_provider") == provider:
                document["active_provider"] = None
                cleared = True
            return cleared

        local = AuthStore(self.path, lock_timeout=self.lock_timeout) if self.lender is not None else self
        return local.transact(change)

    def _own_lock(self, timeout: Seconds | None) -> FileLock:
        # `main` locks `<real auth.json>` with its suffix swapped, so homes linking one store share it.
        real = Path(os.path.realpath(self.path)) if self.path.is_symlink() else self.path
        return FileLock(real.with_suffix(".lock"), timeout=self.lock_timeout if timeout is None else timeout)

    def lock(self, timeout: Seconds | None = None) -> AbstractContextManager[object]:
        """This store's lock, then the root's when it borrows from one that exists (`main`'s order)."""
        if self.lender is None:
            return self._own_lock(timeout)
        return self._both(timeout)

    @contextmanager
    def _both(self, timeout: Seconds | None) -> Generator[None]:
        with self._own_lock(timeout):
            if self.lender is not None and self.lender.path.exists():
                with self.lender.lock(timeout):
                    yield
            else:
                yield

    def _document(self) -> tuple[dict[str, Any], bool]:
        """The file as a document, and whether a writer may replace it (not when it does not decode)."""
        value = read_json(self.path)
        if value is MISSING:
            return normalized({}), True
        if isinstance(value, Corrupt) or not isinstance(value, dict):
            return normalized({}), False
        return normalized(value), True

    def read(self) -> AuthSnapshot:
        document, sound = self._document()
        if self.lender is None:
            return AuthSnapshot.parse(document, corrupt=not sound)
        # A root store that does not decode lends nothing; it never breaks the profile's reads.
        view, lent = layered(document, self.lender._document()[0])
        return AuthSnapshot.parse(view, corrupt=not sound, lent=lent, lender=self.lender.path.parent)

    def holder(self, provider: str, row_id: RowId | None = None) -> AuthStore:
        """The store whose file holds a login (*row_id* None) or a pool row, as the files say now: the
        root's for a login this profile lacks, or a row of a pool it owns no row of."""
        if self.lender is None:
            return self
        own, _ = self._document()
        lent, sound = self.lender._document()
        if not sound:
            return self
        if row_id is None:
            return self.lender if lends_login(own, lent, provider) else self
        pool = lent.get("credential_pool")
        rows = pool.get(provider) if isinstance(pool, dict) else None
        held = any(isinstance(r, dict) and r.get("id") == row_id for r in rows or ())
        return self.lender if held and not has_rows(own, provider) else self

    def _load_locked(self) -> dict[str, Any]:
        value = read_json(self.path)
        if value is MISSING:
            return normalized({})
        if isinstance(value, Corrupt):
            raise CorruptFile(self.path, value)
        if not isinstance(value, dict):
            raise CorruptFile(self.path, Corrupt(json.dumps(value).encode(), "auth.json is not an object"))
        return normalized(value)

    def transact(self, change: Callable[[dict[str, Any]], T], *, timeout: Seconds | None = None,
                 now: float | None = None) -> T:
        """Run *change* on the current document under the lock; write it back only if it changed.
        A profile's change sees what it borrows, and each file gets its part (`lending.split`)."""
        with self.lock(timeout):
            document = self._load_locked()
            lender = self.lender if self.lender is not None and self.lender.path.exists() else None
            lent_document, sound = lender._document() if lender is not None else ({}, False)
            view, lent = layered(document, lent_document) if lender is not None and sound else (document, NOTHING_LENT)
            before = json.dumps(view, sort_keys=True)
            result = change(view)
            if json.dumps(view, sort_keys=True) == before:
                return result
            if lender is None or not sound:
                self._write(view, now)
                return result
            mine, root = split(view, document, lent_document, lent)
            if json.dumps(root, sort_keys=True) != json.dumps(lent_document, sort_keys=True):
                lender._write(root, now)
            if json.dumps(mine, sort_keys=True) != json.dumps(document, sort_keys=True):
                self._write(mine, now)
            return result

    def _write(self, document: dict[str, Any], now: float | None) -> None:
        document["version"] = STORE_VERSION
        document["updated_at"] = iso_now(datetime.now(UTC).timestamp() if now is None else now)
        write_secret(self.path, render(document))

    def apply(self, provider: str, row_id: RowId, change: RowChange, *, now: float) -> PoolRow | None:
        """Apply *change* to the row the store holds now. None when the row is gone (removed by
        anyone): an operation on a removed row is refused, never a resurrection."""
        return self.apply_many(provider, [(row_id, change)], now=now).get(row_id)

    def apply_many(self, provider: str, changes: list[tuple[RowId, RowChange]], *, now: float
                   ) -> dict[RowId, PoolRow | None]:
        def edit(document: dict[str, Any]) -> dict[RowId, PoolRow | None]:
            rows = pool_rows(document, provider)
            done: dict[RowId, PoolRow | None] = {}
            for row_id, change in changes:
                index = next((i for i, r in enumerate(rows) if isinstance(r, dict) and r.get("id") == row_id), None)
                if index is None:
                    done[row_id] = None
                    continue
                row = rows[index]
                if not change(row, now):
                    del rows[index]
                    done[row_id] = None
                    continue
                row["row_version"] = _int(row.get("row_version")) + 1
                done[row_id] = parse_row(provider, _freeze(row))
            return done

        return self.transact(edit, now=now)
