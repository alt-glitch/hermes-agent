"""One SQLite file: its writer connection, its schema, its typed busy outcome.

The caller (an entry point) opens a `Database` once per file and hands it down: one writer
connection per process per file, so writes from this process never contend with each other.
Every write is one `BEGIN IMMEDIATE` transaction with a bounded, jittered retry; contention past
that is `StoreBusy`, never an empty answer.

A file a server reads from many threads (a profile's `state.db`) also keeps a few read connections (`Readers`): in
WAL a reader neither waits for the writer nor holds it up, so one long read (a chat's whole history) no longer
queues every other read of the file, and no read queues behind a write, as `main`'s read pool serves them.
"""

import logging
import os
import random
import sqlite3
import stat
import tempfile
import threading
import time
import weakref
from collections.abc import Callable, Generator, Iterator
from contextlib import ExitStack, closing, contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, TypeVar

from hermes.core.fs import FileLock
from hermes.core.proc import probe_held
from hermes.core.units import Millis, Seconds, to_seconds

if TYPE_CHECKING:
    from hermes.store.migrate import Plan, UpgradeReport

T = TypeVar("T")

_log = logging.getLogger(__name__)
_NT = os.name == "nt"
_O_PATH = getattr(os, "O_PATH", 0)  # Linux: a descriptor that pins an inode and holds no POSIX locks
_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)

BUSY_TIMEOUT_MS = Millis(5000)
INSPECT_TIMEOUT = Seconds(5.0)  # how long a diagnostic read waits on a live writer
WRITE_ATTEMPTS = 4

READERS = 8                    # read connections alive at once on one file (`main`'s _READ_POOL_MAX)
READERS_PER_PROCESS = 24       # on every file of the process: a gateway serving many profiles opens a state.db for
                               # each, and a per-file ceiling alone grows with them (`main`'s _READ_POOL_PROCESS_MAX,
                               # its #98573: the descriptors pushed the terminal tool's pipes into EMFILE)
READER_WAIT = Seconds(0.5)     # how long a read waits for a busy file's reader before it takes the writer's
                               # connection, slower but never wedged (`main`'s _READ_POOL_WAIT_S)
_reader_permits = threading.BoundedSemaphore(READERS_PER_PROCESS)


def build_lock(path: Path) -> str:
    """Held while a long write that can give way runs on the file at *path* (`hermes.store.state_indexes`)."""
    return f"{path}.build.lock"


def wanted_lock(path: Path) -> str:
    """Held by a writer waiting for such a build: the build gives way while anyone holds it."""
    return f"{path}.build-wanted.lock"


@contextmanager
def giving_way(path: Path) -> Generator[None]:
    """Around a write into the file at *path* made outside `Database` (a backup restored page by page into the live
    file): a build holding the file gives way for its length, as it does for `Database.write`, instead of the write
    waiting the whole build out."""
    with ExitStack() as waiting:
        if probe_held(build_lock(path)):
            waiting.enter_context(FileLock(wanted_lock(path), timeout=None))
        yield


class StoreError(Exception):
    pass


class UnsafeLink(sqlite3.OperationalError):
    """A database name that is a link Hermes does not follow (`owner_only`): it fails like any other open."""


class StoreBusy(StoreError):
    """Another process held the write lock past the retry budget."""


class SchemaMismatch(StoreError):
    """The file holds a schema this code cannot read or bring up to date (named in the message)."""


def wal_header(path: Path) -> bool:
    """Whether the database header specifies WAL, even on a checkpointed copy."""
    try:
        with path.open("rb") as handle:
            return handle.read(20)[18:19] == b"\x02"
    except OSError:
        return False


def _generation(path: Path) -> tuple[int, ...] | None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode):
        raise sqlite3.OperationalError("expected a regular SQLite database or journal")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


@contextmanager
def inspect_database(path: Path, *, timeout: Seconds = INSPECT_TIMEOUT) -> Generator[sqlite3.Connection]:
    """A diagnostic must not create WAL sidecars. Use SQLite's locking for a live writer.
    A checkpointed WAL database or one copied without its index needs a private snapshot.
    Never mark the original immutable: a writer can start and checkpoint between reads."""
    path = path.resolve()
    wal, shm = Path(f"{path}-wal"), Path(f"{path}-shm")
    for _ in range(3):
        if (wal.exists() and shm.exists()) or not wal_header(path):
            with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=timeout,
                                         isolation_level=None)) as conn:
                yield conn
            return
        with tempfile.TemporaryDirectory(prefix="hermes-wal-") as folder:
            copy = Path(folder) / path.name
            before = _generation(path), _generation(wal)
            try:
                # Path.copy uses a copy-on-write clone when the filesystem supports it.
                path.copy(copy)
                if before[1] is not None:
                    wal.copy(Path(folder) / wal.name)
            except FileNotFoundError:
                continue
            except OSError as error:
                raise sqlite3.OperationalError("cannot snapshot the database for inspection") from error
            if before != (_generation(path), _generation(wal)):
                continue
            with closing(sqlite3.connect(copy, timeout=timeout, isolation_level=None)) as conn:
                conn.execute("PRAGMA query_only=ON")
                yield conn
            return
    raise sqlite3.OperationalError("database changed during inspection")


def statements(script: str) -> Iterator[str]:
    """Split a DDL script into whole statements (trigger bodies hold `;`)."""
    pending = ""
    for line in script.splitlines(keepends=True):
        if not pending and line.startswith("--"):
            continue
        pending += line
        if sqlite3.complete_statement(pending):
            yield pending.strip()
            pending = ""


def _identity(path: Path) -> tuple[int, int] | None:
    try:
        info = os.stat(path)
    except OSError:
        return None
    return info.st_dev, info.st_ino


def owner_only(path: Path) -> None:
    """Make a database about to be opened for writing, and its `-wal`/`-shm`, mode 0600 (`main`'s
    `_secure_state_db_files`, 1916cb249d): a new file is created 0600, so SQLite gives its sidecars the
    same mode; an existing one is tightened through an inode pinned without a lock-bearing descriptor
    (closing an ordinary one would drop this process's POSIX locks on the file, a live connection's
    included). A link is refused (`UnsafeLink`) before SQLite can follow it (#109857), except the
    operator's own link from the database's name to an existing store of theirs (#145075), which is
    followed; the store it names is tightened too, as `main`'s registry does (it resolves the name before
    the store is secured)."""
    if _NT:
        return
    try:
        os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_NOFOLLOW | os.O_CLOEXEC, 0o600))
    except FileExistsError:  # an existing file, or a link (O_EXCL never follows one)
        pass
    except (IsADirectoryError, PermissionError):
        return  # not a database, or a folder this user cannot write: SQLite's own open error says so
    for name in (path, path.with_name(path.name + "-wal"), path.with_name(path.name + "-shm")):
        try:
            found = os.lstat(name)
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(found.st_mode):
            if name == path and _operators_link(path, found):
                target = path.resolve()  # main's registry resolves the name first, so the store is tightened
                if stat.S_IMODE(os.lstat(target).st_mode) != 0o600:
                    _chmod_pinned(target, 0o600)
                continue
            raise UnsafeLink(f"{name} is a symbolic link Hermes does not follow: a database here must be a file, "
                             "or your own link to a store of your own")
        if stat.S_ISREG(found.st_mode) and stat.S_IMODE(found.st_mode) != 0o600:
            try:
                _chmod_pinned(name, 0o600)
            except PermissionError:  # another user's file this user may still write: open it as before
                _log.warning("%s belongs to another user; its mode stays %o", name, stat.S_IMODE(found.st_mode))


def _operators_link(link: Path, found: os.stat_result) -> bool:
    """A link this user owns to an existing file this user owns. A dangling one is refused: SQLite would
    create the store wherever it points, such as an unmounted volume's mount point."""
    try:
        target = os.stat(link)
    except OSError:
        return False
    return found.st_uid == os.geteuid() and target.st_uid == os.geteuid() and stat.S_ISREG(target.st_mode)


def _chmod_pinned(path: Path, mode: int) -> None:
    """chmod the inode `lstat` saw, never a link swapped in since: pinned with O_PATH on Linux, else a
    chmod that does not follow links."""
    if not _O_PATH:
        os.chmod(path, mode, follow_symlinks=False)
        return
    fd = os.open(path, _O_PATH | _O_NOFOLLOW | os.O_CLOEXEC)
    try:
        if stat.S_ISLNK(os.fstat(fd).st_mode):  # swapped in since the lstat
            raise UnsafeLink(f"{path} became a symbolic link while it was being opened")
        try:
            os.chmod(f"/proc/self/fd/{fd}", mode)
        except FileNotFoundError:  # no /proc (a minimal sandbox): leave the mode rather than chmod a name
            _log.debug("no /proc: %s keeps its mode", path)
    finally:
        os.close(fd)


class Readers:
    """The read connections of one file, opened as reads need them (at most *most*, and a process-wide permit each)
    and kept for the next read; a read takes the one used last.

    Each is an ordinary connection made `query_only`, not a `mode=ro` one: a read-only connection cannot recover a
    WAL index another connection is resetting, and answers "disk I/O error" in that instant (`main`'s #100436, which
    it retries)."""

    def __init__(self, path: Path, busy_ms: Millis, most: int) -> None:
        self._path = path
        self._busy_ms = busy_ms
        self._most = most
        self._idle: list[sqlite3.Connection] = []
        self._alive = 0
        self._closed = False
        self._changed = threading.Condition()

    def take(self) -> sqlite3.Connection | None:
        """A reader, or None (read on the writer's) when this file's readers stay busy for `READER_WAIT`, when every
        permit is held by other files (their readers are kept for their stores' lives, so waiting would only cost every
        read of this file the whole wait), or when none can be opened."""
        deadline = time.monotonic() + READER_WAIT
        with self._changed:
            while True:
                if self._closed:
                    return None
                if self._idle:
                    return self._idle.pop()
                if self._alive < self._most and _reader_permits.acquire(blocking=False):
                    self._alive += 1
                    break
                if not self._alive:
                    return None
                left = deadline - time.monotonic()
                if left <= 0:
                    return None
                self._changed.wait(left)
        try:
            return self._connect()
        except (sqlite3.Error, OSError) as error:   # out of descriptors, say: this read takes the writer's
            _log.warning("%s: no read connection (%s); reading on the writer's", self._path, error)
            self._retire(None)
            return None

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._path, timeout=to_seconds(self._busy_ms), isolation_level=None,
                               check_same_thread=False)
        try:
            conn.execute(f"PRAGMA busy_timeout={self._busy_ms}")
            conn.execute("PRAGMA query_only=ON")
        except BaseException:
            conn.close()
            raise
        return conn

    def give(self, conn: sqlite3.Connection) -> None:
        """*conn* back after a read: a transaction the read left open is ended (an idle reader holding a snapshot
        would keep every checkpoint from finishing the WAL)."""
        if conn.in_transaction:
            conn.rollback()
        with self._changed:
            if not self._closed:
                self._idle.append(conn)
                self._changed.notify()
                return
        self._retire(conn)

    def discard(self, conn: sqlite3.Connection) -> None:
        """*conn* closed instead of kept (a read that failed with it)."""
        self._retire(conn)

    def _retire(self, conn: sqlite3.Connection | None) -> None:
        if conn is not None:
            conn.close()
        with self._changed:
            self._alive -= 1
            self._changed.notify()
        _reader_permits.release()

    def close(self) -> None:
        """Closes the idle readers; one still reading closes when it is given back."""
        with self._changed:
            self._closed = True
            idle, self._idle = self._idle, []
            self._changed.notify_all()
        for conn in idle:
            self._retire(conn)


class Database:
    def __init__(self, path: Path, conn: sqlite3.Connection, upgraded: UpgradeReport | None = None) -> None:
        self.path = path
        self._conn = conn
        self._lock = threading.Lock()
        self.upgraded = upgraded  # what opening changed in an existing file (None: nothing)
        self._identity = _identity(path) if str(path) != ":memory:" else None
        self._readers: Readers | None = None

    def _keep_readers(self, readers: Readers) -> None:
        self._readers = readers
        weakref.finalize(self, readers.close)  # a store dropped without `close` (a command's) gives its permits back

    def replaced(self) -> bool:
        """Whether the file at `path` is no longer the one this connection writes: a backup restored, an import
        or a reset swapped or removed it under the live process (its writes would reach no one)."""
        return self._identity is not None and _identity(self.path) != self._identity

    @classmethod
    def open(cls, path: Path, schema: str, init: Callable[[sqlite3.Connection], None], plan: Plan,
             current: int | None, *, backup_dir: Path | None = None, busy_ms: Millis = BUSY_TIMEOUT_MS,
             known: Callable[[sqlite3.Connection], bool] = lambda conn: False,
             private: bool = False, readers: int = 0) -> Database:
        """Open (creating if new) the file at *path*. *schema* names a DDL file in
        `src/hermes/store/schema/`; *init* writes the rows a fresh file starts with, in the
        same transaction as the DDL. An existing file is first brought up to date by *plan*
        (a copy goes to *backup_dir* before its first change), unless *known* says the caller
        already saw this very file up to date, and must then say *current* (None: a file with no
        version, as `main` writes several). *private*: the file and its sidecars are the owner's
        alone (`owner_only`). *readers*: at most this many read connections besides the writer's (`Readers`; 0: reads
        share the writer's connection)."""
        path.parent.mkdir(parents=True, exist_ok=True)
        if private:
            owner_only(path)
        conn = sqlite3.connect(path, timeout=to_seconds(busy_ms), isolation_level=None, check_same_thread=False)
        try:
            conn.execute(f"PRAGMA busy_timeout={busy_ms}")
            conn.execute("PRAGMA foreign_keys=ON")
            database = cls(path, conn)
            if not database._has_schema():
                conn.execute("PRAGMA journal_mode=wal")
                database.write(lambda c: database._create(c, schema, init))
            elif not known(conn):
                database.upgraded = upgrade_existing(path, conn, plan, backup_dir)
            found = plan.version(conn)
            if found != current:
                raise SchemaMismatch(f"{path} has schema {found}, this store writes {current}")
            # Only a WAL file reads beside its writer: in a rollback-journal file (one `main` keeps on
            # `database.journal_mode: delete`) a reader's lock holds off every commit, so reads stay on the writer's
            # connection (main's _holder.py confirms WAL on disk before its pool does).
            if readers and str(path) != ":memory:" and conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal":
                database._keep_readers(Readers(path, busy_ms, readers))
        except BaseException:
            conn.close()
            raise
        return database

    def _has_schema(self) -> bool:
        """Any table at all: a file someone wrote is upgraded, never created over."""
        row = self._conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
                                 " LIMIT 1").fetchone()
        return row is not None

    def _create(self, conn: sqlite3.Connection, schema: str, init: Callable[[sqlite3.Connection], None]) -> None:
        if self._has_schema():
            return  # another process created it while we waited for the lock
        script = (Path(__file__).parent / "schema" / schema).read_text(encoding="utf-8")
        for statement in statements(script):
            conn.execute(statement)
        init(conn)

    def write(self, change: Callable[[sqlite3.Connection], T]) -> T:
        """Run *change* in one immediate transaction; retry the lock a bounded number of times."""
        with self._lock, ExitStack() as waiting:
            said = False
            for attempt in range(WRITE_ATTEMPTS):
                if not said and self._building():
                    # A build that can give way holds the file (any process): say so for the length of this write,
                    # so the build stops and starts again later and the write waits a moment, not the whole build.
                    # Asked again before each try: a build can take the file while this write waits for it.
                    waiting.enter_context(FileLock(wanted_lock(self.path), timeout=None))
                    said = True
                try:
                    self._conn.execute("BEGIN IMMEDIATE")
                except sqlite3.OperationalError as error:
                    if "locked" not in str(error) and "busy" not in str(error):
                        raise
                    time.sleep(random.uniform(0.05, 0.2) * (attempt + 1))
                    continue
                # After another connection changed the schema (an index built beside a server, another process's
                # upgrade), SQLite 3.53 fails the first re-prepared insert into `messages` (its triggers write the
                # full-text tables, whose content is a view of `messages`) with "no such table: messages". A plain
                # statement first loads the new schema, so the change's own statements are prepared against it.
                self._conn.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
                # SQLite can reject COMMIT itself, for example a deferred foreign key.
                # The connection context rolls back on either that or a failed change.
                with self._conn:
                    return change(self._conn)
        raise StoreBusy(f"{self.path}: write lock held by another process")

    def _building(self) -> bool:
        """Whether a build that can give way holds this file now (`build_lock`)."""
        return self._identity is not None and probe_held(build_lock(self.path))

    def maintain(self, run: Callable[[sqlite3.Connection], T]) -> T:
        """*run* on the writer's connection under its lock and in no transaction: for statements that own theirs and
        write (VACUUM, a full-text optimize, a checkpoint), which a reader (`query_only`) refuses."""
        with self._lock:
            return run(self._conn)

    def read(self, query: Callable[[sqlite3.Connection], T]) -> T:
        """*query* on a reader of its own where the file keeps them, else on the writer's connection."""
        readers = self._readers
        conn = readers.take() if readers is not None else None
        if readers is None or conn is None:
            with self._lock:
                return query(self._conn)
        try:
            answer = query(conn)
        except BaseException:
            # The traceback can keep one of its statements open, and an open statement keeps the connection reading
            # the file as it was then: this reader is not reused.
            readers.discard(conn)
            raise
        readers.give(conn)
        return answer

    def close(self) -> None:
        if self._readers is not None:
            self._readers.close()
        with self._lock:
            self._conn.close()


def upgrade_existing(path: Path, conn: sqlite3.Connection, plan: Plan, backup_dir: Path | None) -> UpgradeReport | None:
    """Run *plan* on an existing file; the user is told once, through the log, what changed."""
    from hermes.store.migrate import UpgradeRefused, upgrade

    try:
        report = upgrade(path, plan, backup_dir=backup_dir, conn=conn)
    except UpgradeRefused as refused:
        raise SchemaMismatch(str(refused)) from refused
    if not report.changed:
        return None

    logging.getLogger("hermes.store").warning("%s", report.summary())
    return report
