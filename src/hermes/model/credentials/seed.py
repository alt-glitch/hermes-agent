"""Loading a pool the way `hermes auth` shows it: the stored rows brought in line with their sources.

A provider's rows come from three kinds of source. Keys and logins the user added (`manual`,
`manual:<flow>`) are the store's own and are never touched here. A provider's own sign-in
(`providers.<id>` in the same file, or a file beside it such as `.anthropic_oauth.json`) and logins
borrowed from other programs (`~/.claude/.credentials.json`, `~/.qwen/oauth_creds.json`) appear as one
row per source. Environment keys (`<VAR>` and its numbered siblings) appear as `env:<VAR>` rows.

`load` runs one locked read-modify-write: each live source is upserted into its row (a new row goes
last; a changed key clears the old key's bench), a file-backed row whose source is gone is dropped
(an `env:` row never is: another process may have the variable), Anthropic's rows are put in their
fixed order, and a row whose source is borrowed is written without its secret, only a fingerprint
(`main`'s disk rule, so the two programs write the same rows). The rows returned carry the secrets
the sources hold now.
"""

import json
import re
import secrets
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.core.fs import MISSING, Corrupt, read_json
from hermes.core.secret import Secret
from hermes.model.credentials.lending import SINGLE_USE
from hermes.model.credentials.providers import auth_row, custom_entry
from hermes.model.credentials.store import (
    AuthSnapshot,
    AuthStore,
    PoolRow,
    fingerprint,
    parse_row,
    pool_rows,
    pool_shape,
    tidy_pool,
)

if TYPE_CHECKING:
    from hermes.model.credentials.keychain import Keychain

STATUS_KEYS = (
    "last_status",
    "last_status_at",
    "last_error_code",
    "last_error_reason",
    "last_error_message",
    "last_error_reset_at",
)
# Sources Hermes owns and stores with their secrets; every other non-manual source is borrowed.
OWNED = frozenset(
    {
        ("anthropic", "hermes_pkce"),
        ("minimax-oauth", "oauth"),
        ("nous", "device_code"),
        ("openai-codex", "device_code"),
        ("xai-oauth", "device_code"),
    }
)
SECRET_KEYS = frozenset(
    {
        "access_token",
        "refresh_token",
        "agent_key",
        "api_key",
        "apikey",
        "api_token",
        "auth_token",
        "authorization",
        "bearer_token",
        "client_secret",
        "credential",
        "credentials",
        "id_token",
        "oauth_token",
        "private_key",
        "secret_key",
        "session_token",
        "password",
        "secret",
        "token",
        "tokens",
    }
)
SECRET_SUFFIXES = (
    "_api_key",
    "_api_token",
    "_access_token",
    "_auth_token",
    "_refresh_token",
    "_bearer_token",
    "_client_secret",
    "_id_token",
    "_oauth_token",
    "_private_key",
    "_session_token",
    "_secret_key",
    "_password",
    "_secret",
    "_token",
    "_key",
)
SAFE_KEYS = frozenset(
    {
        "secret_fingerprint",
        "secret_source",
        "token_type",
        "scope",
        "client_id",
        "agent_key_id",
        "agent_key_expires_at",
        "agent_key_expires_in",
        "agent_key_reused",
        "agent_key_obtained_at",
        "expires_at",
        "expires_at_ms",
        "expires_in",
        "last_refresh",
        *STATUS_KEYS,
    }
)
# The order of a row's keys as `main` writes them (its record's field order); others follow.
ROW_ORDER = (
    "id",
    "label",
    "auth_type",
    "priority",
    "source",
    "access_token",
    "refresh_token",
    *STATUS_KEYS,
    "status_cleared_at",
    "base_url",
    "expires_at",
    "expires_at_ms",
    "last_refresh",
    "inference_base_url",
    "agent_key",
    "agent_key_expires_at",
    "request_count",
    "model_cooldowns",
    "model_cooldown_kinds",
)
ANTHROPIC_RANK = {
    "env:ANTHROPIC_TOKEN": 0,
    "env:CLAUDE_CODE_OAUTH_TOKEN": 1,
    "hermes_pkce": 2,
    "claude_code": 3,
    "env:ANTHROPIC_API_KEY": 4,
}
CUSTOM_PREFIX = "custom:"
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")


@dataclass(frozen=True, slots=True)
class Sources:
    """What a pool load reads besides `auth.json`: the environment as the profile sees it (its
    `.env` over the launch environment), the effective config, the profile home, and the account
    home where other programs keep their logins (`None`: read none of them)."""

    environ: Mapping[str, str]
    config: Mapping[str, object] = field(default_factory=dict)
    home: Path | None = None
    user_home: Path | None = None
    keychain: Keychain | None = None   # on macOS (Claude Code keeps its login there)

    def env(self, name: str) -> str:
        return (self.environ.get(name) or "").strip()

    @property
    def adopt_external(self) -> bool:
        """`auth.adopt_external_logins` (default true): borrow Codex CLI / Claude Code logins."""
        section = self.config.get("auth")
        value = section.get("adopt_external_logins", True) if isinstance(section, Mapping) else True
        return value not in (False, "false", "False", "0", 0, "no", "off")


@dataclass(frozen=True, slots=True)
class Seed:
    """One live source's payload for its row: the fields `main` stores, secrets included."""

    source: str
    fields: Mapping[str, object]


def _secret_key(key: str) -> bool:
    name = _CAMEL.sub("_", key.strip()).lower().replace("-", "_").replace(".", "_")
    return bool(name) and name not in SAFE_KEYS and (name in SECRET_KEYS or name.endswith(SECRET_SUFFIXES))


def borrowed(provider: str, source: str) -> bool:
    source = source.strip().lower()
    return bool(source) and source != "manual" and not source.startswith("manual:") and (provider, source) not in OWNED


def disk_row(provider: str, row: Mapping[str, object]) -> dict[str, Any]:
    """The row as it is written: a borrowed source's secrets become one fingerprint."""
    out = dict(row)
    if not borrowed(provider, str(out.get("source") or "")):
        return out
    values = [out.get(k) for k in ("agent_key", "access_token", "refresh_token", "api_key", "token", "secret")]
    values += [v for k, v in out.items() if _secret_key(k)]
    tag = next((fingerprint(str(v)) for v in values if v not in (None, "")), None)
    kept = {k: v for k, v in out.items() if not _secret_key(k)}
    if tag:
        kept["secret_fingerprint"] = tag
    return kept


def ordered(row: Mapping[str, object]) -> dict[str, Any]:
    head = {k: row[k] for k in ROW_ORDER if k in row}
    return head | {k: v for k, v in row.items() if k not in head}


def new_row(source: str, fields: Mapping[str, object], rows: list[Any]) -> dict[str, Any]:
    priority = max((r.get("priority", 0) for r in rows if isinstance(r, dict)), default=-1) + 1
    row = {
        "id": secrets.token_hex(3),
        "label": fields.get("label") or source,
        "auth_type": "api_key",
        "priority": priority,
        "source": source,
        "access_token": "",
        **dict.fromkeys(STATUS_KEYS),
        "request_count": 0,
    }
    row.update((k, v) for k, v in fields.items() if v is not None and k not in ("id", "priority"))
    return ordered(row)


def upsert(rows: list[Any], provider: str, seed: Seed) -> bool:
    """`main`'s rule: the first row of the source takes the payload (its label stays), later duplicates
    go; a changed key clears the row's status. True when the stored row changed."""
    matches = [i for i, r in enumerate(rows) if isinstance(r, dict) and r.get("source") == seed.source]
    if not matches:
        rows.append(new_row(seed.source, seed.fields, rows))
        return True
    for extra in reversed(matches[1:]):
        del rows[extra]
    row = rows[matches[0]]
    before = disk_row(provider, row)
    token = seed.fields.get("access_token")
    held = row.get("access_token") or ""
    changed = token is not None and token != held
    if changed and not held and isinstance(row.get("secret_fingerprint"), str) and row["secret_fingerprint"]:
        changed = fingerprint(str(token)) != row["secret_fingerprint"] if token else True
    for key, value in seed.fields.items():
        if key in ("id", "priority") or value is None or (key == "label" and row.get("label")):
            continue
        row[key] = value
    if changed and (row.get("last_status") is not None or row.get("model_cooldowns")):
        row.update(dict.fromkeys(STATUS_KEYS))
        # `main` writes a cleared cooldown map as no key at all (`PooledCredential.to_dict` drops None).
        row.pop("model_cooldowns", None)
        row.pop("model_cooldown_kinds", None)
    return len(matches) > 1 or disk_row(provider, row) != before


def _manual(source: str) -> bool:
    source = source.strip().lower()
    return source == "manual" or source.startswith("manual:")


def prune(rows: list[Any], provider: str, live: set[str], keep: frozenset[str] = frozenset()) -> bool:
    """Drop rows of file-backed sources that are gone; `env:` rows stay (another process may have the
    variable), and so do the rows in *keep* (the root's, read by a profile that cannot see their files)."""

    def stale(row: Any) -> bool:
        source = str(row.get("source") or "") if isinstance(row, dict) else ""
        if _manual(source) or source in live or source.startswith("env:") or row.get("id") in keep:
            return False
        return borrowed(provider, source) or source == "hermes_pkce"

    kept = [r for r in rows if not stale(r)]
    if len(kept) == len(rows):
        return False
    rows[:] = kept
    return True


def anthropic_order(rows: list[Any]) -> bool:
    """Manual rows first (in their order), then seeded rows in their fixed rank."""
    dicts = [r for r in rows if isinstance(r, dict)]
    manual = sorted((r for r in dicts if _manual(str(r.get("source") or ""))), key=lambda r: r.get("priority", 0))
    seeded = sorted(
        (r for r in dicts if not _manual(str(r.get("source") or ""))),
        key=lambda r: (
            ANTHROPIC_RANK.get(str(r.get("source")), len(ANTHROPIC_RANK)),
            r.get("priority", 0),
            str(r.get("label") or ""),
        ),
    )
    changed = False
    for priority, row in enumerate([*manual, *seeded]):
        if row.get("priority") != priority:
            row["priority"] = priority
            changed = True
    return changed


# Where each provider's rows come from ---------------------------------------------------------


SingletonReader = Callable[[Mapping[str, object], Sources], tuple[list[Seed], set[str]]]
"""(document, sources) -> (live seeds, sources to drop outright)."""


def read_file_json(path: Path) -> dict[str, Any] | None:
    value = read_json(path)
    return value if value is not MISSING and not isinstance(value, Corrupt) and isinstance(value, dict) else None


def singleton_readers() -> Mapping[str, SingletonReader]:
    from hermes.model.credentials import singletons

    return singletons.READERS


def _env_seeds(provider: str, rows: list[Any], sources: Sources) -> list[Seed]:
    row = auth_row(provider)
    if provider == "openrouter":
        keys, base = ("OPENROUTER_API_KEY",), "https://openrouter.ai/api/v1"
    elif row is None or row.auth != "api_key":
        return []
    else:
        keys = (
            ("ANTHROPIC_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY") if provider == "anthropic" else row.keys
        )
        base = (sources.env(row.base_url_env).rstrip("/") if row.base_url_env else "") or row.base_url
    names = list(keys)
    for key in keys:
        n = 2
        while sources.env(f"{key}_{n}"):
            names.append(f"{key}_{n}")
            n += 1
    names += [
        s[4:].strip()
        for r in rows
        if isinstance(r, dict) and (s := str(r.get("source") or "")).startswith("env:") and s[4:].strip() not in names
    ]
    return [
        Seed(f"env:{name}", {"auth_type": pool_auth_type(provider, value), "access_token": value, "base_url": base,
                             "label": name})
        for name in names
        if (value := sources.env(name))
    ]


def pool_auth_type(provider: str, token: str, stated: str = "api_key") -> str:
    """`main`'s `_normalize_pool_auth_type`: a Claude OAuth token (`sk-ant-oat...`) is an OAuth row whatever it
    came in as (an `ANTHROPIC_TOKEN` or `CLAUDE_CODE_OAUTH_TOKEN` seeds one)."""
    return "oauth" if provider == "anthropic" and token.startswith("sk-ant-oat") else stated


def _custom_seeds(provider: str, sources: Sources) -> list[Seed]:
    entry = custom_entry(provider, sources.config)
    if entry is None:
        return []
    key, name = str(entry.get("api_key") or "").strip(), str(entry.get("name") or "").strip()
    if not key:
        return []
    return [
        Seed(
            f"config:{name}",
            {
                "auth_type": "api_key",
                "access_token": key,
                "label": name or f"config:{name}",
                "base_url": str(entry.get("base_url") or "").strip().rstrip("/"),
            },
        )
    ]


def suppressed(document: Mapping[str, object], provider: str) -> set[str]:
    section = document.get("suppressed_sources")
    listed = section.get(provider) if isinstance(section, Mapping) else None
    return {str(s) for s in listed} if isinstance(listed, list) else set()


def seed_document(document: dict[str, Any], provider: str, sources: Sources,
                  keep: frozenset[str] = frozenset()) -> dict[str, str]:
    """Bring *provider*'s rows in *document* in line with its sources; returns each live borrowed
    source's secret (the store keeps only a fingerprint of it). Rows in *keep* are never pruned."""
    shape = pool_shape(document, provider)
    rows = pool_rows(document, provider)
    hidden = suppressed(document, provider)
    seeds: list[Seed] = []
    if provider.startswith(CUSTOM_PREFIX):
        seeds = _custom_seeds(provider, sources)
    else:
        reader = singleton_readers().get(provider)
        if reader is not None:
            found, dropped = reader(document, sources)
            rows[:] = [r for r in rows if not (isinstance(r, dict) and r.get("source") in dropped)]
            seeds += found
        seeds += _env_seeds(provider, rows, sources)
    live = {s.source for s in seeds if s.source not in hidden}
    for seed in seeds:
        if seed.source not in hidden:
            upsert(rows, provider, seed)
    prune(rows, provider, live, keep)
    if provider == "anthropic":
        anthropic_order(rows)
    rows[:] = [disk_row(provider, r) if isinstance(r, dict) else r for r in rows]
    tidy_pool(document, provider, shape)
    return {
        s.source: str(s.fields.get("access_token") or "")
        for s in seeds
        if s.source in live and borrowed(provider, s.source)
    }


def load(store: AuthStore, provider: str, sources: Sources, *, now: float | None = None) -> tuple[PoolRow, ...]:
    """The provider's rows after seeding, in stored order, with live secrets filled in. They are the
    rows as seeded, also where a profile's store keeps none of them (a seeded row of a single-use pool
    it borrows from the root, which `main` holds in memory only)."""
    held: dict[str, str] = {}
    # A profile reading the root's single-use rows is seeded from its own sources; the root's rows stand
    # for the root's files, which it does not see, so they are never pruned here (`main`'s `load_pool`).
    found = store.read()
    keep = frozenset(r.id for r in found.rows(provider)) if provider in found.lent.pools and provider in SINGLE_USE \
        else frozenset()

    def change(document: dict[str, Any]) -> list[PoolRow]:
        held.update(seed_document(document, provider, sources, keep))
        return _stored(AuthSnapshot.parse(document), provider)

    rows = store.transact(change, now=now)
    return tuple(_with_secret(r, held, sources) for r in rows)


def _stored(snapshot: AuthSnapshot, provider: str) -> list[PoolRow]:
    pool = snapshot.data.get("credential_pool")
    raw = pool.get(provider) if isinstance(pool, Mapping) else None
    rows = [parse_row(provider, r) for r in raw or () if isinstance(r, Mapping)]
    return [r for r in rows if r is not None]


def _with_secret(row: PoolRow, held: Mapping[str, str], sources: Sources) -> PoolRow:
    if row.source.startswith("env:"):
        # `main` reads an `env:` row's variable only for a provider it knows (a plugin's that is not
        # loaded, say): otherwise the row holds a fingerprint and nothing to send.
        known = row.provider == "openrouter" or auth_row(row.provider) is not None
        return row.with_secret(Secret(sources.env(row.source[4:]) if known else ""))
    if row.source in held:
        return row.with_secret(Secret(held[row.source]))
    return row


def dumps(document: Mapping[str, object]) -> str:
    return json.dumps(document, indent=2)
