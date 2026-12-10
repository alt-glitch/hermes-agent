"""Exception types of the state store, and the one classifier of storage failures.

``classify`` names a failure's :class:`StorageFault` from its type and codes alone: the store's own exception
classes by class, a SQLite error by its result code, an ``OSError`` by its errno. Message text decides only where
nothing typed is left (a string, or an error that is generic, raised without a code, or a contract error declaring
no cause and wrapping nothing), and then only the phrase the message starts with: a path, title or query inside a
message never steers the cause. Every predicate below, ``storage_errors`` and ``storage_user_copy`` read this one
classifier."""

import errno
import os
import re
import sqlite3

from persistence.core.errors import (
    PERSISTENCE_ERROR_CAUSES, AuthorityRefusal, DiskFull, PersistenceError, SessionWriteGuarded, StorageFault,
)

__all__ = [
    "PERSISTENCE_ERROR_CAUSES",
    "SQLITE_CORRUPT_VTAB",
    "classify",
    "classify_persistence_error",
    "is_disk_full_error",
    "is_disk_io_error",
    "is_fts_scoped_corruption_error",
    "is_lock_contention",
    "is_malformed_db_error",
    "is_malformed_schema_error",
    "is_sqlite_lock_error",
    "is_transient_sqlite_error",
    "sqlite_result_code",
]

# Callers outside this module still match SQLite's I/O report by this text.
_DISK_IO_ERROR_MARKER = "disk i/o error"
SQLITE_CORRUPT_VTAB = sqlite3.SQLITE_CORRUPT_VTAB


class CompressionSessionClosedError(RuntimeError):
    """A durable write targeted a parent already closed by compression."""

    def __init__(self, session_id: str):
        self.session_id = session_id
        super().__init__(
            f"Session {session_id!r} is closed by compression; "
            "adopt its live continuation before appending messages"
        )


class CompressionSessionBusyError(RuntimeError):
    """A non-owner tried to write while compression owns the session."""


class SessionCompressionInProgressError(CompressionSessionBusyError):
    """A concurrent writer collided with a *live* compression lock — transient
    (the compressor publishes in seconds; ``_execute_write`` waits), unlike the
    parent class's other case (a compressor whose own lease is gone: permanent,
    fail fast). Subclassing keeps every existing handler working."""


class PruneRowUnresolvedError(RuntimeError):
    """An in-place prune rewrite could not name the exact live row of a changed message. Raised before
    any write, so the caller commits through ``archive_and_compact`` instead."""


class PruneRowStaleError(PruneRowUnresolvedError):
    """The named live row no longer holds the body the pruner is pruning: another writer already
    rewrote this generation. Unlike plain ambiguity this must NOT fall back to the full writer —
    that writer archives rows it never compared and would republish the stale held text over the
    newer one. Subclassing keeps callers that only know the parent failing closed-enough (they stop
    the in-place path); the prune caller tells the two apart and skips the pass entirely."""


class HeldRowRewrittenError(RuntimeError):
    """A full-writer commit found one of the held rows it was about to archive already rewritten in
    place by another writer. Raised INSIDE the commit's write transaction, after the caller's
    precheck but before any row is archived: a write that lands in that window is exactly the lost
    race the precheck cannot see (#124102). Callers treat it like ``StaleHeldHistory`` — nothing
    written, the pass is a no-op and the newer generation keeps the session."""


class SessionTurnLeaseLostError(RuntimeError):
    """A transcript write presented a turn-lease holder that no longer owns it.
    Fail-fast fencing (no ``_execute_write`` retry): a later writer may already
    be persisting a newer turn, and landing this one would interleave a stale reply."""


class SessionActiveWriteGuardError(RuntimeError):
    """Raised when an active turn lease or compression lock rejects session deletion."""


class StateDbReplacedError(RuntimeError):
    """The state.db path no longer names the file this store holder opened
    (out-of-band cp/mv/restore). In-place FTS repair and fail-open trigger
    dropping cannot fix a generation mismatch; they amplify it."""


class DeletedWalGenerationError(StateDbReplacedError):
    """A live process holds a deleted state.db-wal / -shm generation. Opening or
    writing through this handle would mint a second WAL inode (split-brain ->
    intermittent SQLITE_CORRUPT / IOERR). Stop the writers; never unlink the WAL
    yourself. Subclasses StateDbReplacedError so every consumer that diverts
    transcripts on a replaced store handles this identically."""


# SQLite header application_id (offset 68). Distinct from inode: ``cp`` onto the
# same path keeps st_ino and truncates+rewrites.
_STATE_DB_APPLICATION_ID_OFFSET = 68
_STATE_DB_GENERATION_KEY = "db_file_generation"
_STATE_DB_REPLACED_MSG = (
    "FATAL: state.db was replaced underneath the gateway; refusing further "
    "writes to this file. Divert transcripts to sessions/<id>.jsonl (and the "
    "gateway pending_messages spool) and restore or reopen after operator intervention."
)
STORAGE_RECOVERY_DOCS_URL = "https://hermes-agent.nousresearch.com/docs/user-guide/session-storage-recovery"

# Two layers (#110054): the first sentence is for the person reading a chat bubble or a banner (what
# happened, nothing is lost, the one thing to do); the rest is the operator detail. The phrase
# "deleted state.db-wal or state.db-shm" is the classifier's RPC-wrapped fingerprint — keep it.
_DELETED_WAL_GENERATION_MSG = (
    "FATAL: session storage stopped writing because another Hermes process still holds a deleted "
    "state.db-wal or state.db-shm inode (an old copy of the write-ahead log). Nothing is lost: quit "
    "every Hermes process on this profile (Desktop app, gateway, dashboard, cron), run `hermes doctor` "
    "(it names the processes still holding the log), then start Hermes again. Do not delete the WAL "
    "yourself and do not run `hermes doctor --fix` while they are running. "
    f"Guide: {STORAGE_RECOVERY_DOCS_URL} "
    "Detail: the path names a different (or missing) generation than the one this process holds "
    "open; opening or writing through it would mint a second WAL (split-brain). "
    "database.journal_mode: delete is operator containment, not a new default."
)


class StateDbCorruptError(sqlite3.DatabaseError):
    """A live store holder observed structural (non-FTS, non-replaced) corruption and
    is quarantined: sticky for the handle's life — writes fail fast, no reopen,
    no close-time checkpoint (a handle that kept writing after the first error
    checkpointed 15 pages under wrong page numbers and turned a readable file
    into "file is not a database"; SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE on 3.12+
    also stops SQLite's own). Subclasses sqlite3.DatabaseError so every degrade
    path keeps working. Recovery boundary: restart on a repaired/restored file.

    Stopping the writes is what prevents that; skipping the explicit checkpoint is the second line of
    defence. SQLite still runs its own last-connection checkpoint inside ``close()`` (and deletes the
    ``-wal`` sidecar) unless ``SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE`` is set — Python exposes it via
    ``Connection.setconfig()`` on 3.12+, so quarantine disables the close-time checkpoint there and the WAL
    survives on disk for forensics; on 3.11 the internal checkpoint is unavoidable (post-quarantine it can
    only carry pre-corruption committed frames, since no further writes are accepted). See #90837.
    """


_STATE_DB_CORRUPT_MSG = (
    "FATAL: state.db reported structural corruption (database disk image is "
    "malformed outside the FTS shadow tables) on a live handle; refusing further "
    "writes, automatic reopen, and the close-time WAL checkpoint on this file. "
    "Stop the gateway, then run `hermes sessions recover --source <state.db> "
    "--inspect-only` or restore a snapshot. Unwritten transcripts are diverted to "
    "sessions/<id>.jsonl (and the gateway pending_messages spool)."
)



# The store's own classes whose fault is not a declared ``cause``. Order matters: a subclass precedes its base.
_FAULT_BY_TYPE: tuple[tuple[type[BaseException], StorageFault], ...] = (
    (SessionTurnLeaseLostError, StorageFault.TURN_LEASE),
    (CompressionSessionClosedError, StorageFault.COMPRESSION_CLOSED),
    (CompressionSessionBusyError, StorageFault.COMPRESSION),
    (DeletedWalGenerationError, StorageFault.DELETED_WAL),
    (StateDbReplacedError, StorageFault.REPLACED),
    (StateDbCorruptError, StorageFault.CORRUPT),
    # A delete refused by a live turn lease or compression lock: fencing, so the turn-lease guidance.
    (SessionActiveWriteGuardError, StorageFault.TURN_LEASE),
    (SessionWriteGuarded, StorageFault.TURN_LEASE),
    # Its ``cause`` is the shared "disk" bucket; the fault is the full disk.
    (DiskFull, StorageFault.DISK_FULL),
)
# A ``Name: message`` string (the open failure the store records as text) keeps the class name.
_FAULT_BY_TYPE_NAME = {cls.__name__: fault for cls, fault in _FAULT_BY_TYPE}
_FAULT_BY_CAUSE = {fault.cause: fault for fault in StorageFault if fault is not StorageFault.DISK_FULL}
# An authority refusal is classified by its wire code: a session busy with other work is "busy, retry".
_FAULT_BY_REFUSAL = {"session_busy": StorageFault.LOCKED, "oneshot_busy": StorageFault.LOCKED}

# SQLite result code -> fault: an extended code is looked up whole, then by its primary code (the low byte).
# Any other code (a constraint, a syntax error, a missing table, CANTOPEN) is not a storage fault.
_FAULT_BY_SQLITE_CODE = {
    # FTS5 scopes the damage to its own index; the transcript rows are intact.
    sqlite3.SQLITE_CORRUPT_VTAB: StorageFault.FTS_INDEX,
    # A flush rejected by the session-row foreign key: the row was deleted under a live agent.
    sqlite3.SQLITE_CONSTRAINT_FOREIGNKEY: StorageFault.SESSION_ROW_MISSING,
    sqlite3.SQLITE_BUSY: StorageFault.LOCKED,
    sqlite3.SQLITE_LOCKED: StorageFault.LOCKED,
    sqlite3.SQLITE_FULL: StorageFault.DISK_FULL,
    sqlite3.SQLITE_CORRUPT: StorageFault.CORRUPT,
    sqlite3.SQLITE_NOTADB: StorageFault.CORRUPT,
    sqlite3.SQLITE_IOERR: StorageFault.DISK,
    sqlite3.SQLITE_READONLY: StorageFault.DISK,
}

# errno -> fault. A quota is a full disk for this user; EDQUOT does not exist on Windows.
_FAULT_BY_ERRNO = {
    code: fault
    for name, fault in (
        ("ENOSPC", StorageFault.DISK_FULL), ("EDQUOT", StorageFault.DISK_FULL), ("EROFS", StorageFault.DISK),
        ("EACCES", StorageFault.DISK), ("EPERM", StorageFault.DISK), ("EIO", StorageFault.DISK),
    )
    if (code := getattr(errno, name, None)) is not None
}
# ``[WinError N]`` in a Windows OSError's text: ERROR_DISK_FULL and ERROR_HANDLE_DISK_FULL.
_FAULT_BY_WINERROR = {112: StorageFault.DISK_FULL, 39: StorageFault.DISK_FULL}

# The phrases SQLite begins its own reports with (``sqlite3_errstr`` and FTS5's corruption reports), as the result
# code each stands for: an error raised without a code, or its text, keeps the phrase and nothing else.
_SQLITE_CODE_BY_PHRASE = (
    ("database is locked", sqlite3.SQLITE_BUSY),
    ("database table is locked", sqlite3.SQLITE_LOCKED),
    ("database schema is locked", sqlite3.SQLITE_LOCKED),
    ("database or disk is full", sqlite3.SQLITE_FULL),
    ("disk i/o error", sqlite3.SQLITE_IOERR),
    ("attempt to write a readonly database", sqlite3.SQLITE_READONLY),
    ("database disk image is malformed", sqlite3.SQLITE_CORRUPT),
    ("malformed database schema", sqlite3.SQLITE_CORRUPT),
    ("file is not a database", sqlite3.SQLITE_NOTADB),
    ("foreign key constraint failed", sqlite3.SQLITE_CONSTRAINT_FOREIGNKEY),
    ("unable to open database file", sqlite3.SQLITE_CANTOPEN),
    ("fts5: corrupt", sqlite3.SQLITE_CORRUPT_VTAB),
    ("malformed inverted index for fts5 table", sqlite3.SQLITE_CORRUPT_VTAB),
)
_MALFORMED_SCHEMA_PHRASE = "malformed database schema"
_MALFORMED_IMAGE_PHRASES = (_MALFORMED_SCHEMA_PHRASE, "database disk image is malformed")

# How the messages this store raises at open begin. The open failure reaches the CLI banner, the TUI and the
# gateway's home-channel notice as a string, so these openings are all that is left of their type.
_FAULT_BY_OWN_PHRASE = (
    ("state.db was replaced underneath", StorageFault.REPLACED),
    ("session storage stopped writing because another hermes process still holds a deleted", StorageFault.DELETED_WAL),
    ("state.db reported structural corruption", StorageFault.CORRUPT),
    ("state.db is not writable", StorageFault.DISK),
    ("could not verify journal mode", StorageFault.LOCKED),
)

# Text that crossed a process boundary may lead with the exception's class name (or the ``FATAL`` banner), then an
# OSError's ``[Errno N]``; what follows is the message proper.
_NAME_PREFIX = re.compile(r"([A-Za-z_][\w.]*): ")
_OS_CODE_PREFIX = re.compile(r"\[(Errno|WinError) (\d+)\] ")


def _fault_of_sqlite_code(code: int) -> StorageFault:
    return _FAULT_BY_SQLITE_CODE.get(code) or _FAULT_BY_SQLITE_CODE.get(code & 0xFF, StorageFault.UNKNOWN)


_FAULT_BY_PHRASE = (
    *((phrase, _fault_of_sqlite_code(code)) for phrase, code in _SQLITE_CODE_BY_PHRASE),
    *((os.strerror(code).lower(), fault) for code, fault in _FAULT_BY_ERRNO.items()),
    ("there is not enough space on the disk", StorageFault.DISK_FULL),
    *_FAULT_BY_OWN_PHRASE,
)


def _split_name(text: str) -> tuple[str, str]:
    """``(class name, message)`` of an error's text; the name is empty when the text has none."""
    text = text.strip()
    prefix = _NAME_PREFIX.match(text)
    return (prefix[1], text[prefix.end():]) if prefix is not None else ("", text)


def _leads(text: str) -> tuple[str, str]:
    """The lowercased starts a phrase may stand at: the message after a ``Name: `` prefix, and the whole text
    (``fts5: corrupt ...`` has the shape of a prefix)."""
    return _split_name(text)[1].lower(), text.strip().lower()


def _first_match(text: str, table):
    """The value of the first phrase in *table* that *text*'s message starts with, or None."""
    for lead in _leads(text):
        for phrase, value in table:
            if lead.startswith(phrase):
                return value
    return None


def _fault_of_text(text: str) -> StorageFault:
    name, message = _split_name(text)
    fault = _FAULT_BY_TYPE_NAME.get(name)
    if fault is not None:
        return fault
    os_code = _OS_CODE_PREFIX.match(message)
    if os_code is not None:
        table = _FAULT_BY_ERRNO if os_code[1] == "Errno" else _FAULT_BY_WINERROR
        return table.get(int(os_code[2]), StorageFault.UNKNOWN)
    return _first_match(text, _FAULT_BY_PHRASE) or StorageFault.UNKNOWN


def _fault_of_type(error: BaseException) -> StorageFault | None:
    """The fault *error*'s type and codes decide, or None when they carry none (a generic class, a SQLite error
    raised without a code, a contract error declaring no cause, an OSError without errno)."""
    for cls, fault in _FAULT_BY_TYPE:
        if isinstance(error, cls):
            return fault
    if isinstance(error, AuthorityRefusal):
        return _FAULT_BY_REFUSAL.get(error.reason, StorageFault.UNKNOWN)
    if isinstance(error, PersistenceError):
        return _FAULT_BY_CAUSE[error.cause] if error.cause != "unknown" else None
    if isinstance(error, sqlite3.Error):
        code = getattr(error, "sqlite_errorcode", None)
        return _fault_of_sqlite_code(code) if isinstance(code, int) else None
    if isinstance(error, OSError) and error.errno is not None:
        return _FAULT_BY_ERRNO.get(error.errno, StorageFault.UNKNOWN)
    return None


def _deciding_error(error: BaseException) -> BaseException:
    """*error*, or, while its type carries no fault, the error it wraps (``raise ... from``): a translation or a
    restatement keeps the original's meaning."""
    seen = {id(error)}
    while _fault_of_type(error) is None and error.__cause__ is not None and id(error.__cause__) not in seen:
        error = error.__cause__
        seen.add(id(error))
    return error


def classify(error: BaseException | str | None) -> StorageFault:
    """The fault behind *error* (an exception, or the text of one that crossed a process boundary)."""
    if error is None:
        return StorageFault.UNKNOWN
    if isinstance(error, str):
        return _fault_of_text(error)
    deciding = _deciding_error(error)
    fault = _fault_of_type(deciding)
    return fault if fault is not None else _fault_of_text(str(deciding))


def sqlite_result_code(error: BaseException) -> int | None:
    """The SQLite result code behind *error*: its own, or for one raised without a code, the code of the error it
    wraps or the one its leading phrase stands for. None when there is none."""
    deciding = _deciding_error(error)
    code = getattr(deciding, "sqlite_errorcode", None)
    if isinstance(code, int):
        return code
    return None if _fault_of_type(deciding) is not None else _first_match(str(deciding), _SQLITE_CODE_BY_PHRASE)


def _primary_code(error: BaseException) -> int | None:
    code = sqlite_result_code(error)
    return None if code is None else code & 0xFF


def _starts_with(error: BaseException, phrases: tuple[str, ...]) -> bool:
    return any(lead.startswith(phrases) for lead in _leads(str(error)))


def classify_persistence_error(exc_or_str) -> str:
    """Coarse cause bucket (PERSISTENCE_ERROR_CAUSES) so the user's guidance matches: "locked" = busy, retry;
    "disk" = full/read-only/permissions; "compression" = a live lease refused the write; "compression_closed" =
    adopt the rotated session id; "turn_lease" = fencing, not storage; "corrupt" = file damage (repair path, not
    disk space); "fts_index" = SQLite scoped the corruption to the FTS index (the transcript store is not damaged);
    "replaced" = main-file replacement; "deleted_wal" = a retired sidecar generation requiring capture inspection;
    "session_row_missing" = the session row was deleted under a live agent (FK rejection; the flush recreates it)."""
    return classify(exc_or_str).cause


def is_lock_contention(exc_or_str) -> bool:
    """Busy right now (SQLITE_BUSY / SQLITE_LOCKED, ``StoreContention``): wait and retry, never treat as damage."""
    return classify(exc_or_str) is StorageFault.LOCKED


is_sqlite_lock_error = is_lock_contention


def is_disk_full_error(exc: BaseException | str | None) -> bool:
    """The filesystem cannot take another write: ENOSPC / EDQUOT, SQLITE_FULL, the contract's ``DiskFull``."""
    return classify(exc) is StorageFault.DISK_FULL


def is_fts_scoped_corruption_error(exc_or_str) -> bool:
    """Corruption SQLite itself attributes to the FTS index layer (``SQLITE_CORRUPT_VTAB``). Bare
    ``SQLITE_CORRUPT`` / ``SQLITE_NOTADB`` carry no object scope, so they fail closed as whole-file damage."""
    return classify(exc_or_str) is StorageFault.FTS_INDEX


def is_malformed_schema_error(exc: BaseException) -> bool:
    """Only SQLite's malformed-schema report: ``sqlite_master`` itself is inconsistent (typically a duplicate
    ``CREATE VIRTUAL TABLE messages_fts`` row), canonical rows are intact and recovery rebuilds only the FTS layer.
    SQLite reports it as SQLITE_CORRUPT like any damaged page, so the phrase is what tells it apart; a generic
    "disk image is malformed" may be any B-tree page, so runtime repair must fail closed on it."""
    return (
        isinstance(exc, sqlite3.DatabaseError)
        and _primary_code(exc) == sqlite3.SQLITE_CORRUPT
        and _starts_with(_deciding_error(exc), (_MALFORMED_SCHEMA_PHRASE,))
    )


def is_malformed_db_error(exc: BaseException) -> bool:
    """Malformed-schema OR generic corrupt-image error, or this store's quarantine for one. Diagnostics / offline
    recovery only; runtime repair must use :func:`is_malformed_schema_error`."""
    if isinstance(exc, StateDbCorruptError):
        return True
    return (
        isinstance(exc, sqlite3.DatabaseError)
        and _primary_code(exc) == sqlite3.SQLITE_CORRUPT
        and _starts_with(_deciding_error(exc), _MALFORMED_IMAGE_PHRASES)
    )


def is_disk_io_error(exc: BaseException) -> bool:
    """SQLITE_IOERR in any of its extended forms."""
    return _primary_code(exc) == sqlite3.SQLITE_IOERR


def _is_no_more_rows(exc: BaseException) -> bool:
    """Transient engine error on contended WAL appends (retries like locked/busy). SQLite's own report for it
    arrives with a class and code that differ between builds, so its leading phrase is the signal."""
    return _starts_with(exc, ("no more rows available",))


def is_transient_sqlite_error(exc: BaseException) -> bool:
    """"Busy right now", not "damaged": lock contention or an I/O error, one predicate so retry and the HTTP
    503-vs-500 split cannot drift apart. Corruption is deliberately absent: a malformed store must surface, not be
    retried into a timeout."""
    return isinstance(exc, sqlite3.OperationalError) and (
        classify(exc) is StorageFault.LOCKED or is_disk_io_error(exc)
    )
