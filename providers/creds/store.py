"""``auth.json``: one profile home's credential store, its lock, and how pool rows merge.

On disk the file stays v1, so old files load and old Hermes processes keep reading and
writing it::

    {"version": 1, "providers": {<id>: {...}}, "active_provider": <id> | null,
     "credential_pool": {<pool key>: [row, ...]}, "suppressed_sources": {<pool key>: [source]},
     "updated_at": <iso>}

A file in the older ``{"systems": {"nous_portal": {...}}}`` shape loads as ``providers.nous``.

Every write is a read-modify-write under ``auth.lock``: a flock beside the file a symlinked
``auth.json`` points at (so homes sharing one store share one lock), reentrant per thread,
with a timeout. Saves are atomic, mode 0600, in a 0700 directory. The path is re-resolved from
``get_hermes_home()`` on every call: one process serves many profiles.

A pool row's health is two events, each with its time: a verdict (``last_status`` stamped
``last_status_at``) and a deliberate clear (``status_cleared_at``). Two views of one row merge
by keeping the latest event, so the merge is commutative and a reset after a mark is never
undone by a process that saw neither (POOL-STATE-MERGE).
"""

from __future__ import annotations

import errno
import hashlib
import json
import logging
import os
import re
import shutil
import threading
import time
from collections.abc import Generator, Iterable, Mapping
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Any

from hermes_constants import get_default_hermes_root, get_hermes_home, mkdir_under_hermes_home, secure_parent_dir
from utils import atomic_json_write

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None
try:
    import msvcrt
except ImportError:  # POSIX
    msvcrt = None

logger = logging.getLogger("hermes_cli.auth")

VERSION = 1
LOCK_TIMEOUT_SECONDS = 15.0

STATUS_EXHAUSTED = "exhausted"
STATUS_DEAD = "dead"
STATUS_OK = "ok"

# A verdict: what failed and how long it benches the row. The sizing keys travel with it, or an
# adopted 30 s throttle bench reads as the kindless hour.
STATUS_FIELDS = (
    "last_status", "last_status_at", "last_error_code", "last_error_reason", "last_error_message",
    "last_error_reset_at")
SIZING_FIELDS = ("failure_reason", "cooldown_kind", "transient_strikes", "transient_at")
# One token generation: written together, adopted together.
TOKEN_FIELDS = (
    "access_token", "refresh_token", "expires_at", "expires_at_ms", "expires_in", "obtained_at",
    "last_refresh", "agent_key", "agent_key_expires_at", "agent_key_expires_in", "agent_key_id",
    "agent_key_obtained_at", "agent_key_reused", "scope", "inference_base_url")


# --- timestamps ---------------------------------------------------------------------------------

def parse_ts(value: Any) -> float | None:
    """Epoch seconds from epoch seconds, epoch milliseconds or ISO-8601; None when absent or unparseable."""
    if value is None or value == "" or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        numeric = float(value)
    else:
        raw = str(value).strip()
        try:
            numeric = float(raw)
        except ValueError:
            try:
                return datetime.fromisoformat(raw).timestamp()
            except ValueError:
                return None
    if numeric <= 0:
        return None
    return numeric / 1000.0 if numeric > 1_000_000_000_000 else numeric


# --- paths --------------------------------------------------------------------------------------

def auth_path() -> Path:
    """The bound profile home's ``auth.json``."""
    return get_hermes_home() / "auth.json"


def root_auth_path() -> Path | None:
    """The root home's ``auth.json`` when the bound home is a named profile, else None."""
    try:
        root = get_default_hermes_root()
    except Exception:
        return None
    return None if same_path(get_hermes_home(), root) else root / "auth.json"


def same_path(left: Path, right: Path) -> bool:
    try:
        return left.resolve(strict=False) == right.resolve(strict=False)
    except OSError:
        return left == right


def lock_path_for(path: Path) -> Path:
    """The lock beside the file an atomic replace writes (a symlink's target), so every home linking one
    store takes one lock. Only when no shared lock exists and none can be made there does it stay beside
    the link; an existing shared lock is always the one taken."""
    link_lock = path.with_suffix(".lock")
    shared = Path(os.path.realpath(path)).with_suffix(".lock") if path.is_symlink() else link_lock
    if shared == link_lock or shared.exists() or os.access(shared.parent, os.W_OK):
        return shared
    return link_lock


# --- the lock -----------------------------------------------------------------------------------

# Contention, not breakage: POSIX flock reports EAGAIN, msvcrt EACCES (which a real ACL denial also
# uses, so it stays retried). Anything else cannot clear by waiting and propagates at once.
_CONTENTION = frozenset(c for c in (errno.EACCES, errno.EAGAIN, getattr(errno, "EDEADLK", None)) if c is not None)
_holders: dict[str, threading.local] = {}
_holders_guard = threading.Lock()


def holder_for(path: Path) -> threading.local:
    """The per-thread reentrancy record of one canonical store path."""
    try:
        key = str(path.resolve(strict=False))
    except OSError:
        key = str(path)
    with _holders_guard:
        return _holders.setdefault(key, threading.local())


def _kernel_lock(handle: IO[str], acquire: bool) -> None:
    if fcntl is not None:
        fcntl.flock(handle.fileno(), (fcntl.LOCK_EX | fcntl.LOCK_NB) if acquire else fcntl.LOCK_UN)
    elif msvcrt is not None:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK if acquire else msvcrt.LK_UNLCK, 1)  # ty: ignore[missing-attribute]


def _open_lock(path: Path) -> IO[str]:
    """Open (creating) *path* for locking; a lock another account made is opened read-only (the kernel
    lock needs no write access, only the pid stamp does)."""
    if msvcrt is not None and (not path.exists() or path.stat().st_size == 0):
        try:
            path.write_text(" ", encoding="utf-8")  # msvcrt.locking needs a non-empty file
        except OSError:
            pass
    try:
        return path.open("r+" if msvcrt is not None else "a+", encoding="utf-8")
    except PermissionError:
        if not path.exists():
            raise
        return path.open("r", encoding="utf-8-sig")


def _holder_hint(path: Path) -> str:
    """Name a live holder from the pid it stamped; silent for a dead or absent one."""
    try:
        pid = int(path.read_text(encoding="utf-8-sig", errors="replace").split()[0])
    except (OSError, ValueError, IndexError):
        return ""
    if pid <= 0 or pid == os.getpid():
        return ""
    if os.name == "posix":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return ""
        except OSError:
            pass  # alive but not signalable
    return f"another hermes process (pid {pid}) probably still holds it"


def _stamp(handle: IO[str], text: str) -> None:
    try:
        handle.truncate(0)
        handle.write(text)
        handle.flush()
    except OSError:
        pass


@contextmanager
def file_lock(lock_path: Path, holder: threading.local, timeout_seconds: float, timeout_message: str) -> Generator[None, None, None]:
    """Cross-process advisory lock on *lock_path*, reentrant per thread through *holder*.

    Waits up to *timeout_seconds* (at least 1 s; 0 means one try), then raises ``TimeoutError`` with
    *timeout_message* and the holder's pid when it stamped one."""
    if getattr(holder, "depth", 0) > 0:
        holder.depth += 1
        try:
            yield
        finally:
            holder.depth -= 1
        return
    mkdir_under_hermes_home(lock_path.parent)  # never recreates a deleted profile home
    with ExitStack() as stack:
        handle = None
        if fcntl is not None or msvcrt is not None:
            handle = stack.enter_context(_open_lock(lock_path))
            deadline = time.monotonic() + (0.0 if timeout_seconds <= 0 else max(1.0, timeout_seconds))
            while True:
                try:
                    _kernel_lock(handle, True)
                    break
                except OSError as exc:
                    if not (isinstance(exc, BlockingIOError) or exc.errno in _CONTENTION):
                        raise
                    if time.monotonic() >= deadline:
                        hint = _holder_hint(lock_path)
                        raise TimeoutError(f"{timeout_message}; {hint}" if hint else timeout_message) from None
                    time.sleep(0.05)
        holder.depth = 1
        try:
            if handle is not None:
                _stamp(handle, f"{os.getpid()}\n")
            yield
        finally:
            holder.depth = 0
            if handle is not None:
                _stamp(handle, " " if msvcrt is not None else "")
                try:
                    _kernel_lock(handle, False)
                except OSError:
                    pass


@contextmanager
def lock(path: Path | None = None, timeout_seconds: float = LOCK_TIMEOUT_SECONDS) -> Generator[None, None, None]:
    """Hold the lock of one ``auth.json`` (the bound home's by default) for a read-modify-write."""
    target = path if path is not None else auth_path()
    lock_file = lock_path_for(target)
    with file_lock(lock_file, holder_for(target), timeout_seconds,
                   f"Timed out waiting for auth store lock ({lock_file})"):
        yield


# --- load and save ------------------------------------------------------------------------------

def empty() -> dict[str, Any]:
    return {"version": VERSION, "providers": {}}


def _read_text(path: Path) -> str:
    """Read *path*, riding out the moment a Windows reader collides with another process's replace."""
    for delay in (0.02, 0.04, 0.08, 0.1, 0.1, 0.1):
        try:
            return path.read_text(encoding="utf-8-sig")
        except PermissionError:
            if os.name != "nt":
                raise
            time.sleep(delay)
    return path.read_text(encoding="utf-8-sig")


def load(path: Path | None = None) -> dict[str, Any]:
    """The parsed store; an empty one when the file is absent or corrupt (a corrupt file is copied to
    ``auth.json.corrupt`` first). An unreadable file raises: every caller read-modify-writes, so an empty
    store here would erase every credential."""
    path = path if path is not None else auth_path()
    if not path.exists():
        return empty()
    try:
        raw = json.loads(_read_text(path))
    except OSError:
        logger.warning("auth: could not read %s, leaving the store on disk untouched "
                       "rather than degrading to an empty one", path, exc_info=True)
        raise
    except (ValueError, UnicodeDecodeError) as exc:
        corrupt = path.with_suffix(".json.corrupt")
        try:
            shutil.copy2(path, corrupt)
            note = "Corrupt file preserved at"
        except OSError:
            note = "A copy could NOT be preserved at"
        logger.warning("auth: failed to parse %s (%s), starting with empty store. %s %s", path, exc, note, corrupt)
        return empty()
    if isinstance(raw, dict) and (isinstance(raw.get("providers"), dict) or isinstance(raw.get("credential_pool"), dict)):
        if not isinstance(raw.get("providers"), dict):
            raw["providers"] = {}
        return raw
    if isinstance(raw, dict) and isinstance(raw.get("systems"), dict):  # the pre-v1 shape
        providers = {"nous": raw["systems"]["nous_portal"]} if "nous_portal" in raw["systems"] else {}
        return {**empty(), "providers": providers, "active_provider": "nous" if providers else None}
    return empty()


def write_private_json(target: Path, data: Any, **dump_kwargs: Any) -> None:
    """Credential JSON: 0600, under a 0700 parent, temp file created 0600 before any byte lands."""
    mkdir_under_hermes_home(target.parent)
    secure_parent_dir(target)
    atomic_json_write(target, data, mode=0o600, **dump_kwargs)


def save(store: dict[str, Any], path: Path | None = None) -> Path:
    """Atomically write *store*; the caller holds ``lock(path)``."""
    target = path if path is not None else auth_path()
    store["version"] = VERSION
    store["updated_at"] = datetime.now(UTC).isoformat()
    write_private_json(target, store, fsync_dir=True)
    return target


def section(store: dict[str, Any], key: str) -> dict[str, Any]:
    """``store[key]`` as a dict, replacing a missing or malformed value in place."""
    value = store.get(key)
    if not isinstance(value, dict):
        value = store[key] = {}
    return value


def signature(path: Path | None = None) -> tuple[int, int, int] | None:
    """``(inode, size, mtime_ns)`` of the store, or None when absent: a cheap "did anyone write it"."""
    try:
        st = (path if path is not None else auth_path()).stat()
    except OSError:
        return None
    return st.st_ino, st.st_size, st.st_mtime_ns


# --- borrowed secrets never reach disk ----------------------------------------------------------

# Sources Hermes owns and may persist with their secret; any other non-manual source is a reference
# to a secret that lives elsewhere (an env var, another CLI's file), so new sources fail closed.
_OWNED_SOURCES = frozenset({
    ("anthropic", "hermes_pkce"), ("minimax-oauth", "oauth"), ("nous", "device_code"),
    ("openai-codex", "device_code"), ("xai-oauth", "device_code")})
_SAFE_METADATA_KEYS = frozenset({
    "secret_fingerprint", "secret_source", "token_type", "scope", "client_id", "agent_key_id",
    "agent_key_expires_at", "agent_key_expires_in", "agent_key_reused", "agent_key_obtained_at",
    "expires_at", "expires_at_ms", "expires_in", "last_refresh", *STATUS_FIELDS})
_SECRET_KEYS = frozenset({
    "access_token", "refresh_token", "agent_key", "api_key", "apikey", "api_token", "auth_token",
    "authorization", "bearer_token", "client_secret", "credential", "credentials", "id_token",
    "oauth_token", "private_key", "secret_key", "session_token", "password", "secret", "token", "tokens"})
_SECRET_SUFFIXES = (
    "_api_key", "_api_token", "_access_token", "_auth_token", "_refresh_token", "_bearer_token",
    "_client_secret", "_id_token", "_oauth_token", "_private_key", "_session_token", "_secret_key",
    "_password", "_secret", "_token", "_key")
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")


def is_borrowed_source(source: Any, provider: Any = None) -> bool:
    """A source whose secret lives outside Hermes: its row is persisted without the secret."""
    src = str(source or "").strip().lower()
    if not src or src == "manual" or src.startswith("manual:"):
        return False
    return (str(provider or "").strip().lower(), src) not in _OWNED_SOURCES


def is_secret_key(key: Any) -> bool:
    name = _CAMEL.sub("_", str(key or "").strip()).lower().replace("-", "_").replace(".", "_")
    if not name or name in _SAFE_METADATA_KEYS:
        return False
    return name in _SECRET_KEYS or name.endswith(_SECRET_SUFFIXES)


def fingerprint(value: Any) -> str | None:
    """``sha256:<16 hex>`` of one secret value: what a sanitized row keeps instead of the secret."""
    text = "" if value is None else str(value)
    if not text:
        return None
    return "sha256:" + hashlib.sha256(text.encode("utf-8", errors="surrogatepass")).hexdigest()[:16]


def sanitize_row(row: Mapping[str, Any], provider: Any = None) -> dict[str, Any]:
    """*row* as it may be written: a borrowed row loses every secret value and keeps a fingerprint."""
    result = dict(row)
    if not is_borrowed_source(result.get("source"), provider):
        return result
    preferred = [result.get(k) for k in ("agent_key", "access_token", "refresh_token", "api_key", "token", "secret")]
    stamp = next((fp for v in (*preferred, *(v for k, v in result.items() if is_secret_key(k)))
                  if (fp := fingerprint(v))), None)
    if stamp is None and str(result.get("secret_fingerprint") or "").startswith("sha256:"):
        stamp = result["secret_fingerprint"]
    clean = {k: v for k, v in result.items() if not is_secret_key(k)}
    if stamp:
        clean["secret_fingerprint"] = stamp
    return clean


# --- merging two views of one row ---------------------------------------------------------------

def _mark_at(row: Mapping[str, Any]) -> float | None:
    """When *row*'s verdict was observed; None when it holds no verdict. A verdict with no time (a very
    old row) is older than everything."""
    if row.get("last_status") in (None, "", STATUS_OK):
        return None
    return parse_ts(row.get("last_status_at")) or 0.0


def merge_health(a: Mapping[str, Any], b: Mapping[str, Any]) -> dict[str, Any]:
    """The verdict, clear marker and model cooldowns two views of one row agree on: the latest event wins.

    Commutative: ``merge_health(a, b) == merge_health(b, a)``. A clear newer than every verdict leaves the
    row healthy; a verdict newer than every clear stands with its error and sizing fields. Model cooldowns
    come from the side whose clear is newer (that reset cleared the other's), else the later reset per model.
    Keys absent from the result (sizing fields of a cleared row) are absent on purpose."""
    clears = [c for r in (a, b) if (c := parse_ts(r.get("status_cleared_at")))]
    cleared = max(clears) if clears else None
    marks = [(at, r) for r in (a, b) if (at := _mark_at(r)) is not None]
    out: dict[str, Any] = {f: None for f in STATUS_FIELDS}
    out["status_cleared_at"] = cleared
    winner = max(marks, key=lambda m: (m[0], m[1].get("last_status") == STATUS_DEAD, _sort_key(m[1]))) if marks else None
    if winner is not None and (cleared is None or winner[0] > cleared):
        src = winner[1]
        out.update({f: src.get(f) for f in STATUS_FIELDS})
        out.update({f: src[f] for f in SIZING_FIELDS if src.get(f) is not None})
    elif STATUS_OK in (a.get("last_status"), b.get("last_status")):
        out["last_status"] = STATUS_OK
    a_clear, b_clear = parse_ts(a.get("status_cleared_at")) or 0.0, parse_ts(b.get("status_cleared_at")) or 0.0
    sides = [a if a_clear > b_clear else b] if a_clear != b_clear else [a, b]
    cooldowns: dict[str, float] = {}
    for r in sides:
        for model, until in _dict(r, "model_cooldowns").items():
            if isinstance(until, (int, float)):
                cooldowns[model] = max(float(until), cooldowns.get(model, float("-inf")))
    kinds = {}
    for model, until in cooldowns.items():
        named = sorted(str(k) for r in sides if _dict(r, "model_cooldowns").get(model) == until
                       and (k := _dict(r, "model_cooldown_kinds").get(model)))
        if named:
            kinds[model] = named[-1]
    out["model_cooldowns"] = cooldowns or None
    out["model_cooldown_kinds"] = kinds or None
    return out


def _dict(row: Mapping[str, Any], key: str) -> dict[str, Any]:
    value = row.get(key)
    return value if isinstance(value, dict) else {}


def _sort_key(row: Mapping[str, Any]) -> str:
    """A total order on verdicts observed at the same instant, so ties merge the same either way round."""
    return json.dumps({f: row.get(f) for f in (*STATUS_FIELDS, *SIZING_FIELDS)}, sort_keys=True, default=str)


def token_identity(row: Mapping[str, Any] | None) -> tuple[Any, ...]:
    """The generation a row holds: its token pair, or (for a borrowed row) the fingerprint of its secret."""
    if not isinstance(row, Mapping):
        return (None, None)
    pair = (row.get("access_token"), row.get("refresh_token"))
    return pair if any(pair) else (None, None, row.get("secret_fingerprint"))


def merge_row(disk: Mapping[str, Any] | None, row: Mapping[str, Any], *, base: tuple[Any, ...] | None = None) -> dict[str, Any]:
    """*row* (one writer's whole view) merged onto the stored *disk* row.

    *base* is the token generation the writer last read. When the disk moved past it, a peer rotated
    the grant: its generation stays, and the writer's DEAD verdict (scoped to the pair it saw) is dropped.
    When the writer's own generation replaces a different stored one (a rotation or re-login), the stored
    verdicts were about the replaced pair and the writer's health stands. Otherwise health merges by event
    time (``merge_health``) and the use count never goes down."""
    merged = dict(row)
    if not isinstance(disk, Mapping):
        return merged
    disk_gen, row_gen = token_identity(disk), token_identity(row)
    if disk_gen != row_gen and base is not None and any(disk_gen) and disk_gen != base:
        for name in (*TOKEN_FIELDS, "secret_fingerprint"):
            if name in disk:
                merged[name] = disk[name]
            else:
                merged.pop(name, None)
        theirs = dict(row) if row.get("last_status") != STATUS_DEAD else {
            k: v for k, v in row.items() if k not in (*STATUS_FIELDS, *SIZING_FIELDS)}
        health = merge_health(disk, theirs)
    elif disk_gen != row_gen and any(row_gen) and any(disk_gen):
        health = merge_health(row, {"status_cleared_at": disk.get("status_cleared_at")})
    else:
        health = merge_health(disk, row)
    for name in SIZING_FIELDS:
        merged.pop(name, None)
    merged.update(health)
    for name in ("status_cleared_at", "model_cooldowns", "model_cooldown_kinds"):
        if merged.get(name) is None:
            merged.pop(name, None)  # absent when unset, as rows are written
    count = max(int(disk.get("request_count") or 0), int(row.get("request_count") or 0))
    if count:
        merged["request_count"] = count
    return merged


# --- pool rows ----------------------------------------------------------------------------------

def rows_of(store: Mapping[str, Any], key: str) -> list[dict[str, Any]]:
    pools = store.get("credential_pool")
    rows = pools.get(key) if isinstance(pools, dict) else None
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


def write_rows(
    key: str, rows: Iterable[Mapping[str, Any]], *, provider: str | None = None, removed_ids: Iterable[str] = (),
    bases: Mapping[str, tuple[Any, ...]] | None = None, path: Path | None = None, update_only: bool = False,
) -> list[dict[str, Any]]:
    """Merge one writer's view of pool *key* into the store and return the stored rows.

    Each row merges onto its stored twin (``merge_row``); rows stored but absent from *rows* (added
    concurrently) are kept unless named in *removed_ids*. ``update_only`` touches stored rows only (a
    profile writing back rows it borrows from the root store never adds or deletes them)."""
    removed = {r for r in removed_ids if r}
    bases = bases or {}
    with lock(path):
        store = load(path)
        stored = rows_of(store, key)
        by_id = {r["id"]: r for r in stored if r.get("id")}
        incoming = [sanitize_row(r, provider or key) for r in rows]
        incoming_ids = {r.get("id") for r in incoming if r.get("id")}
        if update_only:
            updates = {r["id"]: r for r in incoming if r.get("id") in by_id}
            merged = [merge_row(r, updates[r["id"]], base=bases.get(r["id"])) if r.get("id") in updates else r
                      for r in stored]
            if merged == stored:
                return stored
        else:
            merged = [merge_row(by_id.get(r.get("id")), r, base=bases.get(r.get("id"))) for r in incoming]
            merged += [sanitize_row(r, provider or key) for r in stored
                       if r.get("id") and r["id"] not in incoming_ids and r["id"] not in removed]
        section(store, "credential_pool")[key] = merged
        save(store, path)
        return merged


# --- suppressed sources (``hermes auth remove`` keeps a seeded source from coming back) ----------

def suppressed(key: str, path: Path | None = None) -> frozenset[str]:
    try:
        listed = section(load(path), "suppressed_sources").get(key)
    except OSError:
        return frozenset()
    return frozenset(map(str, listed)) if isinstance(listed, (list, dict)) else frozenset()


def suppress(key: str, source: str, path: Path | None = None) -> None:
    with lock(path):
        store = load(path)
        sources = section(store, "suppressed_sources")
        listed = [str(s) for s in (sources.get(key) or ())] if isinstance(sources.get(key), (list, dict)) else []
        if source not in listed:
            listed.append(source)
        sources[key] = listed
        save(store, path)


def unsuppress(key: str, source: str, path: Path | None = None) -> bool:
    with lock(path):
        store = load(path)
        sources = store.get("suppressed_sources")
        if not isinstance(sources, dict):
            return False
        listed = sources.get(key)
        if not isinstance(listed, (list, dict)) or source not in listed:
            return False
        remaining = [str(s) for s in listed if str(s) != source]
        if remaining:
            sources[key] = remaining
        else:
            sources.pop(key, None)
        if not sources:
            store.pop("suppressed_sources", None)
        save(store, path)
        return True
