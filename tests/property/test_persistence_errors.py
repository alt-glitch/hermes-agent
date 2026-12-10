"""C06: the cause of a storage failure is a function of the error's type and codes, never of its text.

``str(OSError)`` carries the path and a SQLite message can quote user text, so a classifier that reads message
substrings ("locked", "busy", "malformed", "turn lease") reads a full disk under ``/home/u/busy-projects`` as
"database locked", a read-only mount named ``turn lease notes`` as a lost turn lease, and a search for ``busy:x`` or a
``malformed JSON`` value as contention or damage; "malformed" also latches the whole store as damaged.

Every view of the cause (both classifier entry points, the predicates, the user copy, the backend's translation into
the contract's errors, the health latch) must equal a table keyed by (class, code) alone, for any message text.
"""

import errno
import sqlite3
from contextlib import closing

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

import storage_errors
from persistence.core.errors import (
    AuthorityRefusal,
    CompressionBusy,
    CompressionClosed,
    CompressionInProgress,
    Conflict,
    CorruptStoreError,
    DeletedWalGeneration,
    DiskFull,
    ExportTooLarge,
    MalformedSchema,
    NotFound,
    PermanentStoreError,
    SearchIndexCorrupt,
    SessionRowMissing,
    SessionWriteGuarded,
    StoreContention,
    StoreQuarantined,
    StoreReplaced,
    StoreUnavailable,
    TransientStoreError,
    TurnLeaseLost,
)
from persistence.sqlite._backend import translated
from persistence.sqlite._state import errors as state_errors
from persistence.sqlite._state.health import is_structural_corruption_error
from storage_user_copy import describe_storage_failure

# The table: what each (class, code) means to the user, as (cause, GUI code).
LOCKED = ("locked", "storage_locked")
DISK_FULL = ("disk", "disk_full")
UNWRITABLE = ("disk", "storage_readonly")
CORRUPT = ("corrupt", "storage_corrupt")
INDEX = ("fts_index", "storage_index_corrupt")
ROW_MISSING = ("session_row_missing", "storage_session_missing")
COMPRESSION = ("compression", "storage_busy")
ROTATED = ("compression_closed", "storage_session_rotated")
TURN_LEASE = ("turn_lease", "storage_busy")
REPLACED = ("replaced", "storage_replaced")
DELETED_WAL = ("deleted_wal", "storage_replaced")
UNKNOWN = ("unknown", "storage_unavailable")

_SQLITE_EXACT = {267: INDEX, 787: ROW_MISSING}  # SQLITE_CORRUPT_VTAB, SQLITE_CONSTRAINT_FOREIGNKEY
_SQLITE_PRIMARY = {5: LOCKED, 6: LOCKED, 13: DISK_FULL, 11: CORRUPT, 26: CORRUPT, 10: UNWRITABLE, 8: UNWRITABLE}
_ERRNO = {errno.ENOSPC: DISK_FULL, getattr(errno, "EDQUOT", errno.ENOSPC): DISK_FULL, errno.EROFS: UNWRITABLE,
          errno.EACCES: UNWRITABLE, errno.EPERM: UNWRITABLE, errno.EIO: UNWRITABLE}


def _expected_sqlite(code: int) -> tuple[str, str]:
    return _SQLITE_EXACT.get(code) or _SQLITE_PRIMARY.get(code & 0xFF, UNKNOWN)


def _expected_contract_class(code: int, text: str) -> type:
    """The contract error the backend translates a SQLite error into."""
    primary, lead = code & 0xFF, text.strip().lower()
    if lead.startswith("no more rows available"):
        return StoreContention
    by_code = {5: StoreContention, 6: StoreContention, 13: DiskFull, 10: TransientStoreError, 14: StoreUnavailable}
    if code == 267:
        return SearchIndexCorrupt
    if primary in (11, 26):
        return MalformedSchema if primary == 11 and lead.startswith("malformed database schema") else CorruptStoreError
    return by_code.get(primary, PermanentStoreError)


def _views(error) -> dict:
    return {
        "cause": storage_errors.classify_persistence_error(error),
        "store cause": state_errors.classify_persistence_error(error),
        "code": describe_storage_failure(error).code,
        "disk full": storage_errors.is_disk_full_error(error),
        "lock": storage_errors.is_sqlite_lock_error(error),
        "contention": storage_errors.is_lock_contention(error),
        "index": storage_errors.is_fts_scoped_corruption_error(error),
    }


def _expected(meaning: tuple[str, str]) -> dict:
    cause, code = meaning
    return {"cause": cause, "store cause": cause, "code": code, "disk full": code == "disk_full",
            "lock": cause == "locked", "contention": cause == "locked", "index": cause == "fts_index"}


def _translate(error: sqlite3.Error) -> Exception:
    with pytest.raises(Exception) as raised, translated():
        raise error
    return raised.value


def _assert_sqlite_meaning(error: sqlite3.Error, code: int) -> None:
    meaning = _expected_sqlite(code)
    assert _views(error) == _expected(meaning)
    contract = _translate(error)
    assert type(contract) is _expected_contract_class(code, str(error))
    assert _views(contract) == _expected(meaning)
    malformed_schema = str(error).strip().lower().startswith("malformed database schema")
    structural = isinstance(error, sqlite3.DatabaseError) and meaning == CORRUPT and not malformed_schema
    assert is_structural_corruption_error(error) is structural


# Text a user controls ends up inside messages: profile and home paths, session titles, search queries, table and
# column names quoted back. It is built from the very words the old classifier matched.
_TRIGGERS = (
    "locked", "busy", "malformed", "turn lease", "database is locked", "database or disk is full", "disk I/O error",
    "read-only", "readonly", "no space left on device", "disk full", "closed by compression", "being compressed",
    "compression lease", "was replaced underneath", "deleted state.db-wal", "FOREIGN KEY constraint failed",
    "fts5: corrupt", "messages_fts", "file is not a database", "not a database", "ENOSPC", "disk quota exceeded",
)
_word = st.sampled_from(_TRIGGERS) | st.text(max_size=12)
_path = st.lists(_word, min_size=1, max_size=4).map(lambda parts: "/home/u/" + "/".join(parts) + "/.hermes/state.db")
_title = st.lists(_word, max_size=6).map(" ".join)
_noisy = st.one_of(_path, _title, st.text(max_size=60), st.tuples(_title, _path).map(lambda pair: f"{pair[0]}: {pair[1]}"))

_SQLITE_CLASSES = (sqlite3.Error, sqlite3.DatabaseError, sqlite3.OperationalError, sqlite3.IntegrityError,
                   sqlite3.InterfaceError, sqlite3.ProgrammingError, sqlite3.DataError, sqlite3.InternalError,
                   sqlite3.NotSupportedError)
_REAL_CODES = (5, 6, 8, 10, 11, 13, 14, 19, 26, 267, 517, 522, 778, 787, 1032, 1555, 2067, 1)


@settings(max_examples=600, deadline=None)
@given(st.sampled_from(_SQLITE_CLASSES), st.sampled_from(_REAL_CODES) | st.integers(0, 1 << 16), _noisy)
@example(sqlite3.OperationalError, sqlite3.SQLITE_ERROR, "no such column: busy")
@example(sqlite3.OperationalError, sqlite3.SQLITE_ERROR, "malformed JSON")
@example(sqlite3.OperationalError, sqlite3.SQLITE_ERROR, "no such table: turn lease")
@example(sqlite3.OperationalError, sqlite3.SQLITE_FULL, "database or disk is full: /srv/locked/state.db")
@example(sqlite3.DatabaseError, sqlite3.SQLITE_CORRUPT, "database disk image is malformed (busy)")
def test_a_sqlite_error_means_what_its_result_code_means(cls, code, text):
    error = cls(text)
    error.sqlite_errorcode = code
    _assert_sqlite_meaning(error, code)


@settings(max_examples=400, deadline=None)
@given(st.sampled_from(sorted(errno.errorcode)), _noisy, _noisy)
@example(errno.ENOSPC, "No space left on device", "/home/u/busy-projects/.hermes/state.db")
@example(errno.ENOSPC, "No space left on device", "/srv/locked/state.db")
@example(errno.EROFS, "Read-only file system", "/mnt/turn lease notes/state.db")
def test_an_os_error_means_what_its_errno_means(code, strerror, filename):
    error = OSError(code, strerror, filename)
    meaning = _ERRNO.get(code, UNKNOWN)
    assert _views(error) == _expected(meaning)
    # Its text keeps the errno: a string that crossed a process boundary means the same.
    assert _views(str(error)) == _expected(meaning)
    assert _views(f"{type(error).__name__}: {error}") == _expected(meaning)


# The store's own classes, built around text: each means what its class means.
_OWN_CLASSES = {
    "contention": (StoreContention, LOCKED), "disk full": (DiskFull, DISK_FULL),
    "transient": (TransientStoreError, UNWRITABLE), "corrupt": (CorruptStoreError, CORRUPT),
    "quarantined": (StoreQuarantined, CORRUPT), "malformed schema": (MalformedSchema, CORRUPT),
    "index": (SearchIndexCorrupt, INDEX), "replaced": (StoreReplaced, REPLACED),
    "deleted wal": (DeletedWalGeneration, DELETED_WAL), "closed": (lambda t: CompressionClosed(t, t), ROTATED),
    "compression busy": (lambda t: CompressionBusy(t, t), COMPRESSION),
    "compression in progress": (lambda t: CompressionInProgress(t, t), COMPRESSION),
    "turn lease": (lambda t: TurnLeaseLost(t, t), TURN_LEASE), "row missing": (SessionRowMissing, ROW_MISSING),
    "write guarded": (lambda t: SessionWriteGuarded(t, t), TURN_LEASE),
    "store turn lease": (state_errors.SessionTurnLeaseLostError, TURN_LEASE),
    "store closed": (state_errors.CompressionSessionClosedError, ROTATED),
    "store compression busy": (state_errors.CompressionSessionBusyError, COMPRESSION),
    "store compression in progress": (state_errors.SessionCompressionInProgressError, COMPRESSION),
    "store replaced": (state_errors.StateDbReplacedError, REPLACED),
    "store deleted wal": (state_errors.DeletedWalGenerationError, DELETED_WAL),
    "store quarantined": (state_errors.StateDbCorruptError, CORRUPT),
    "store write guard": (state_errors.SessionActiveWriteGuardError, TURN_LEASE),
    "session busy refusal": (lambda t: AuthorityRefusal("session_busy", field=t, detail=t), LOCKED),
    "other refusal": (lambda t: AuthorityRefusal("queue_full", field=t, detail=t), UNKNOWN),
    # Declaring no cause and wrapping nothing, their text names a session or entity id: never a cause.
    "not found": (lambda t: NotFound("session", t), UNKNOWN),
    "conflict": (lambda t: Conflict("session", t), UNKNOWN),
    "export too large": (lambda t: ExportTooLarge(t, 2, 1), UNKNOWN),
}


@settings(max_examples=600, deadline=None)
@given(st.sampled_from(sorted(_OWN_CLASSES)), _noisy)
@example("not found", "database is locked")
@example("conflict", "/home/u/busy-projects")
def test_the_stores_own_errors_mean_what_their_class_means(label, text):
    make, meaning = _OWN_CLASSES[label]
    assert _views(make(text)) == _expected(meaning)


@settings(max_examples=300, deadline=None)
@given(st.sampled_from(_SQLITE_CLASSES), st.sampled_from(_REAL_CODES), _noisy, _noisy)
def test_a_wrapper_without_a_cause_of_its_own_means_what_it_wraps(cls, code, inner_text, outer_text):
    inner = cls(inner_text)
    inner.sqlite_errorcode = code
    for outer in (PermanentStoreError(outer_text), RuntimeError(outer_text), sqlite3.OperationalError(outer_text)):
        outer.__cause__ = inner
        assert _views(outer) == _expected(_expected_sqlite(code))


# Text with no type at all (the open failure the CLI, TUI and gateway keep as a string): only the phrase SQLite or
# the store begins its report with counts, never what follows it.
_LEADING_PHRASES = (
    ("database is locked", LOCKED), ("database table is locked", LOCKED), ("database or disk is full", DISK_FULL),
    ("disk I/O error", UNWRITABLE), ("attempt to write a readonly database", UNWRITABLE),
    ("database disk image is malformed", CORRUPT), ("malformed database schema (t)", CORRUPT),
    ("file is not a database", CORRUPT), ("FOREIGN KEY constraint failed", ROW_MISSING),
    ("unable to open database file", UNKNOWN), ('fts5: corruption found reading blob 1 from table "messages_fts"', INDEX),
    ("OperationalError: database is locked", LOCKED), ("DatabaseError: file is not a database", CORRUPT),
    ("[Errno 28] No space left on device", DISK_FULL), ("PermissionError: [Errno 13] Permission denied", UNWRITABLE),
    ("[Errno 2] No such file or directory", UNKNOWN),
    (str(state_errors.StateDbReplacedError(state_errors._STATE_DB_REPLACED_MSG)), REPLACED),
    (str(state_errors.DeletedWalGenerationError(state_errors._DELETED_WAL_GENERATION_MSG)), DELETED_WAL),
    (state_errors._STATE_DB_CORRUPT_MSG, CORRUPT),
)
# Starts that are no report phrase, no errno and no ``Name: `` prefix: what follows them never decides.
_OTHER_LEADS = ("/home/u/", "Session 'abc' ", "Hermes could not save the turn ", "x ", "123 ")


@settings(max_examples=400, deadline=None)
@given(st.sampled_from(_LEADING_PHRASES), _noisy)
def test_text_means_what_its_leading_phrase_means(phrase_and_meaning, tail):
    phrase, meaning = phrase_and_meaning
    assert _views(f"{phrase} {tail}") == _expected(meaning)


@settings(max_examples=400, deadline=None)
@given(st.sampled_from(_OTHER_LEADS), _noisy)
@example("/home/u/", "busy-projects/.hermes/state.db: database is locked")
@example("Session 'abc' ", "turn lease lost")
def test_text_without_a_leading_report_phrase_has_no_cause(lead, tail):
    assert _views(f"{lead}{tail}") == _expected(UNKNOWN)


# Real SQLite failures, not constructed ones: each still means what its code means when its text is replaced.
def _busy(tmp):
    path = tmp / "busy.db"
    with closing(sqlite3.connect(path, timeout=0, isolation_level=None)) as holder, \
         closing(sqlite3.connect(path, timeout=0, isolation_level=None)) as waiter:
        holder.execute("CREATE TABLE t(x)")
        holder.execute("BEGIN IMMEDIATE")
        waiter.execute("BEGIN IMMEDIATE")


def _full(tmp):
    with closing(sqlite3.connect(tmp / "full.db", isolation_level=None)) as conn:
        conn.execute("CREATE TABLE t(x)")
        conn.execute("PRAGMA max_page_count = 3")
        for _ in range(8):
            conn.execute("INSERT INTO t VALUES (randomblob(8192))")


def _corrupt(tmp):
    path = tmp / "corrupt.db"
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("CREATE TABLE t(x)")
        conn.executemany("INSERT INTO t VALUES (?)", [("a" * 500,)] * 200)
        conn.commit()
    with open(path, "r+b") as fh:
        fh.seek(4096)
        fh.write(b"\xff" * 4096)
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("SELECT count(*), max(length(x)) FROM t").fetchall()


def _not_a_database(tmp):
    (tmp / "notadb.db").write_bytes(b"x" * 4096)
    with closing(sqlite3.connect(tmp / "notadb.db")) as conn:
        conn.execute("SELECT * FROM sqlite_master").fetchall()


def _read_only(tmp):
    path = tmp / "ro.db"
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("CREATE TABLE t(x)")
        conn.commit()
    with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as conn:
        conn.execute("INSERT INTO t VALUES (1)")


def _cannot_open(tmp):
    sqlite3.connect(tmp / "missing-dir" / "x.db")


def _foreign_key(tmp):
    with closing(sqlite3.connect(":memory:")) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("CREATE TABLE sessions(id PRIMARY KEY)")
        conn.execute("CREATE TABLE messages(session_id REFERENCES sessions(id))")
        conn.execute("INSERT INTO messages VALUES ('locked busy')")


def _fts_index(tmp):
    with closing(sqlite3.connect(tmp / "fts.db")) as conn:
        conn.execute("CREATE VIRTUAL TABLE messages_fts USING fts5(content)")
        conn.executemany("INSERT INTO messages_fts VALUES (?)", [(f"hello world {i}",) for i in range(2000)])
        conn.commit()
        conn.execute("UPDATE messages_fts_data SET block = randomblob(length(block)) WHERE id > 10")
        conn.commit()
        conn.execute("SELECT count(*) FROM messages_fts WHERE messages_fts MATCH 'hello'").fetchall()


def _malformed_schema(tmp):
    path = tmp / "schema.db"
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("CREATE TABLE t(x)")
        conn.commit()
        conn.execute("PRAGMA writable_schema = ON")
        conn.execute("INSERT INTO sqlite_master VALUES ('table', 't', 't', 0, 'CREATE TABLE t(x)')")
        conn.commit()
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("SELECT * FROM t").fetchall()


def _search_quoting_user_text(tmp):
    with closing(sqlite3.connect(":memory:")) as conn:
        conn.execute("CREATE VIRTUAL TABLE messages_fts USING fts5(content)")
        conn.execute("SELECT * FROM messages_fts WHERE messages_fts MATCH ?", ("busy:disk",)).fetchall()


def _malformed_json(tmp):
    with closing(sqlite3.connect(":memory:")) as conn:
        conn.execute("SELECT json_extract('{locked', '$.a')").fetchall()


_REAL_FAILURES = {
    "busy": (_busy, sqlite3.SQLITE_BUSY), "full": (_full, sqlite3.SQLITE_FULL),
    "corrupt": (_corrupt, sqlite3.SQLITE_CORRUPT), "not a database": (_not_a_database, sqlite3.SQLITE_NOTADB),
    "read-only": (_read_only, sqlite3.SQLITE_READONLY), "cannot open": (_cannot_open, sqlite3.SQLITE_CANTOPEN),
    "foreign key": (_foreign_key, sqlite3.SQLITE_CONSTRAINT_FOREIGNKEY),
    "fts index": (_fts_index, sqlite3.SQLITE_CORRUPT_VTAB),
    "malformed schema": (_malformed_schema, sqlite3.SQLITE_CORRUPT),
    "search quoting user text": (_search_quoting_user_text, sqlite3.SQLITE_ERROR),
    "malformed json": (_malformed_json, sqlite3.SQLITE_ERROR),
}


@pytest.fixture(scope="module")
def real_failures(tmp_path_factory):
    caught = {}
    for label, (provoke, code) in _REAL_FAILURES.items():
        with pytest.raises(sqlite3.Error) as raised:
            provoke(tmp_path_factory.mktemp(label.replace(" ", "-")))
        assert raised.value.sqlite_errorcode == code, (label, raised.value.sqlite_errorname, str(raised.value))
        caught[label] = raised.value
    return caught


@settings(max_examples=300, deadline=None)
@given(st.sampled_from(sorted(_REAL_FAILURES)), _noisy)
def test_a_real_sqlite_failure_means_what_its_code_means_whatever_its_text(real_failures, label, text):
    real = real_failures[label]
    _assert_sqlite_meaning(real, real.sqlite_errorcode)
    restated = type(real)(text)
    restated.sqlite_errorcode = real.sqlite_errorcode
    _assert_sqlite_meaning(restated, real.sqlite_errorcode)
