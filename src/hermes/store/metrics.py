"""The shared-metrics store and its one sender, on the file `main` keeps them in.

`<home>/telemetry/shared_metrics/metrics.sqlite3` (directory 0700, file 0600), store schema "2" of
`hermes_cli/observability/shared_metrics.py`, so `main` and this build read and write the same file:

- `counter_aggregates`: one row per UTC day, metric, client resource and dimension set; `value` is
  what was counted, `packaged_value` what packages already carry.
- `package_outbox`: immutable delta packages (one per day and resource), their send bookkeeping, and a
  JSON copy in `outbox/<package_id>.json` (the local history, kept 30 days).
- `send_consent_windows` and `consent_marks`: the moments sending was allowed. A package is sent only
  when its whole period lies inside one recorded window, so nothing counted before the user said yes
  ever leaves. `reconcile` is the only writer of windows.
- `telemetry_state`: the random install id, the latches (once per rolling day, per UTC day, ever) and
  the store's schema version.

`Sender` drains the outbox to the ingest service with `main`'s contract: one package claimed at a time
under a 300 s lease and a per-claim token, consent re-read before every package, 202 sent, 400/413
never retried, 429 after its Retry-After, anything else retried 1 s/5 s/25 s (full jitter) and then
after 15 minutes, a package abandoned after 25 attempts. `Metrics` is a profile's recorder: it drops
every row while collection is off, and after a turn packages what is due and starts one send pass on
its own `Background`.
"""

import gzip
import http.client
import json
import logging
import os
import random
import sqlite3
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Final

from hermes.core import metrics as m
from hermes.core.config.store import Unreadable, read_tree
from hermes.core.json import JsonObject, NotJson, parse_object
from hermes.core.layout import config_yaml
from hermes.core.owner import Background, Closed, Job, Stop
from hermes.core.units import EpochSeconds, Millis, Seconds

logger = logging.getLogger(__name__)

STORE_SCHEMA: Final = "2"
HISTORY_DAYS: Final = 30
ROLLING_DAY: Final = timedelta(hours=24)
BUSY: Final = Millis(250)
SCHEMA_BUSY: Final = Millis(5_000)
DEFERRED_MAX: Final = 1_024

REQUEST_TIMEOUT: Final = 30
MAX_ATTEMPTS: Final = 3            # in-process attempts per package per pass
MAX_SEND_ATTEMPTS: Final = 25      # then the package is abandoned
PACKAGES_PER_PASS: Final = 20
GZIP_OVER: Final = 4096
CLAIM_LEASE: Final = timedelta(seconds=300)
FAILURE_BACKOFF: Final = Seconds(15 * 60)
MAX_OBS_ADVANCE: Final = timedelta(days=30)
PERMANENT: Final = frozenset({400, 413})
USER_AGENT: Final = "hermes-agent-shared-metrics/1"
EXIT_WAIT: Final = Seconds(3.0)   # what an exiting process gives its send pass (`main`: 3 s)

_RESOURCE = ("hermes_version", "os_family", "architecture", "install_method")
_STATE_KEYS: Final = {m.ClientActive.NAME: "client_active_recorded_at",
                      m.InstallSnapshot.NAME: "install_snapshot_recorded_at"}
_DDL: Final = (
    "CREATE TABLE IF NOT EXISTS telemetry_state (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    """CREATE TABLE IF NOT EXISTS counter_aggregates (
        period_start TEXT NOT NULL, metric_name TEXT NOT NULL, hermes_version TEXT NOT NULL,
        os_family TEXT NOT NULL, architecture TEXT NOT NULL, install_method TEXT NOT NULL,
        dimensions_json TEXT NOT NULL, value INTEGER NOT NULL, packaged_value INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (period_start, metric_name, hermes_version, os_family, architecture, install_method,
                     dimensions_json))""",
    """CREATE TABLE IF NOT EXISTS package_outbox (
        package_id TEXT PRIMARY KEY, period_start TEXT NOT NULL, period_end TEXT NOT NULL,
        payload_json TEXT NOT NULL, created_at TEXT NOT NULL, exported_at TEXT)""",
)
_SEND_COLUMNS: Final = (("sent_at", "TEXT"), ("send_state", "TEXT"), ("send_attempts", "INTEGER NOT NULL DEFAULT 0"),
                        ("next_attempt_at", "TEXT"), ("last_error", "TEXT"), ("sent_install_id", "TEXT"),
                        ("claim_token", "TEXT"))
_CONSENT_DDL: Final = (
    "CREATE TABLE IF NOT EXISTS send_consent_windows (opened_at TEXT NOT NULL, last_confirmed_at TEXT NOT NULL,"
    " closed_at TEXT)",
    "CREATE TABLE IF NOT EXISTS consent_marks (name TEXT PRIMARY KEY CHECK (name IN ('obs', 'data')),"
    " stamp TEXT NOT NULL)",
)
_MIGRATE_V1: Final = (
    "ALTER TABLE counter_aggregates RENAME TO counter_aggregates_v1",
    _DDL[1],
    "INSERT INTO counter_aggregates SELECT period_start, metric_name, hermes_version, 'unknown', 'unknown',"
    " 'unknown', dimensions_json, value, packaged_value FROM counter_aggregates_v1",
    "DROP TABLE counter_aggregates_v1",
)
_UPSERT: Final = (
    "INSERT INTO counter_aggregates(period_start, metric_name, hermes_version, os_family, architecture,"
    " install_method, dimensions_json, value, packaged_value) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)"
    " ON CONFLICT(period_start, metric_name, hermes_version, os_family, architecture, install_method,"
    " dimensions_json) DO UPDATE SET value = value + excluded.value")
# A package's whole period must lie inside a recorded window; an open one vouches only up to its last
# confirmed moment, so a package running past it waits for the next observation.
_CONSENTED: Final = """EXISTS (SELECT 1 FROM send_consent_windows w
    WHERE package_outbox.period_start >= w.opened_at
      AND package_outbox.period_end <= CASE WHEN w.closed_at IS NULL THEN w.last_confirmed_at ELSE w.closed_at END)"""

type Clock = Callable[[], datetime]
type Write = Callable[[sqlite3.Connection], None]
# The day's configuration snapshot and off-default rows, read when they are due.
type Census = Callable[[], tuple[m.InstallSnapshot, list[m.ConfigOffDefault]]]


def stamp(value: datetime) -> str:
    """`main`'s timestamps: ISO-8601 in UTC with a `Z`."""
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _parse(value: object) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return parsed.astimezone(UTC) if parsed.tzinfo is not None else None


def _compact(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def _busy(error: sqlite3.OperationalError) -> bool:
    return error.sqlite_errorname in ("SQLITE_BUSY", "SQLITE_LOCKED")


def store_path(home: Path) -> Path:
    return home / "telemetry" / "shared_metrics" / "metrics.sqlite3"


class MetricsStore:
    """One profile's counters, packages and consent windows."""

    def __init__(self, home: Path) -> None:
        self.path = store_path(home)
        self.outbox = self.path.parent / "outbox"
        for directory in (self.path.parent, self.outbox):
            directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            directory.chmod(0o700)
        self.path.touch(mode=0o600, exist_ok=True)
        self.path.chmod(0o600)
        self._deferred: list[Write] = []
        with self._write(SCHEMA_BUSY) as db:
            self._ensure_schema(db)

    # -- connections -------------------------------------------------------------------------------

    @contextmanager
    def _read(self) -> Generator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=BUSY / 1000, isolation_level=None)
        try:
            db.row_factory = sqlite3.Row
            yield db
        finally:
            db.close()

    @contextmanager
    def _write(self, busy: Millis = BUSY) -> Generator[sqlite3.Connection]:
        """One `BEGIN IMMEDIATE` transaction: committed on success, rolled back on any error."""
        db = sqlite3.connect(self.path, timeout=busy / 1000, isolation_level=None)
        try:
            db.row_factory = sqlite3.Row
            db.execute(f"PRAGMA busy_timeout={busy}")
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
            except BaseException:
                db.rollback()
                raise
            db.commit()
        finally:
            db.close()

    def _write_or_defer(self, write: Write) -> None:
        """Run *write* after any deferred ones; a store another process holds past the short busy
        timeout keeps them in memory for the next write or `drain` instead of stalling the caller."""
        pending, self._deferred = [*self._deferred, write], []
        try:
            with self._write() as db:
                for item in pending:
                    item(db)
        except sqlite3.OperationalError as error:
            if not _busy(error):
                self._deferred = pending[:-1][-DEFERRED_MAX:]
                raise
            self._deferred = pending[-DEFERRED_MAX:]

    def drain(self, busy: Millis = SCHEMA_BUSY) -> None:
        """Write what contention deferred (at exit, or before packaging)."""
        pending, self._deferred = self._deferred, []
        if not pending:
            return
        try:
            with self._write(busy) as db:
                for item in pending:
                    item(db)
        except sqlite3.OperationalError as error:
            if not _busy(error):
                raise
            self._deferred = [*pending, *self._deferred][-DEFERRED_MAX:]

    def _ensure_schema(self, db: sqlite3.Connection) -> None:
        db.execute(_DDL[0])
        row = db.execute("SELECT value FROM telemetry_state WHERE key = 'schema_version'").fetchone()
        version = None if row is None else str(row[0])
        if version == "1":
            for statement in _MIGRATE_V1:
                db.execute(statement)
            version = STORE_SCHEMA
        if version not in (None, STORE_SCHEMA):
            raise sqlite3.DatabaseError(f"Unsupported shared-metrics store schema version: {version}")
        for statement in (*_DDL[1:], *_CONSENT_DDL):
            db.execute(statement)
        present = {str(r["name"]) for r in db.execute("PRAGMA table_info(package_outbox)")}
        for column, declaration in _SEND_COLUMNS:
            if column not in present:
                db.execute(f"ALTER TABLE package_outbox ADD COLUMN {column} {declaration}")
        db.execute("INSERT INTO telemetry_state(key, value) VALUES ('schema_version', ?)"
                   " ON CONFLICT(key) DO UPDATE SET value = excluded.value", (STORE_SCHEMA,))

    @staticmethod
    def _install_id(db: sqlite3.Connection) -> str:
        db.execute("INSERT OR IGNORE INTO telemetry_state(key, value) VALUES ('install_id', ?)", (str(uuid.uuid4()),))
        return str(db.execute("SELECT value FROM telemetry_state WHERE key = 'install_id'").fetchone()[0])

    # -- counting ----------------------------------------------------------------------------------

    def record(self, metric: m.Metric, resource: m.Resource, now: datetime) -> bool:
        """Count *metric* for *now*'s UTC day under its latch. True when it counted (a deferred write
        reads False: it lands with the next write)."""
        dims = metric.dimensions()
        counted: list[bool] = []

        def count(db: sqlite3.Connection, day: str) -> None:
            self._install_id(db)
            values = (day, metric.NAME, *(resource.as_dict()[c] for c in _RESOURCE), _compact(dims), metric.count)
            db.execute(_UPSERT, values)
            counted.append(True)

        day = now.date().isoformat()
        match metric.LATCH:
            case m.Latch.EVERY:
                self._write_or_defer(lambda db: count(db, day))
            case m.Latch.ROLLING_DAY:
                with self._write() as db:
                    if self._rolling(db, _STATE_KEYS[metric.NAME], now):
                        count(db, day)
            case m.Latch.ONCE_EVER:
                with self._write() as db:
                    key = f"milestone:{dims['milestone']}"
                    if db.execute("INSERT INTO telemetry_state(key, value) VALUES (?, ?) ON CONFLICT(key) DO NOTHING",
                                  (key, stamp(now))).rowcount:
                        count(db, day)
            case m.Latch.DAILY_ONCE:
                base = f"daily_once:{metric.NAME}:" + _compact({k: v for k, v in dims.items() if k != "surface"})
                cutoff = (now.date() - timedelta(days=HISTORY_DAYS)).isoformat()

                def once(db: sqlite3.Connection) -> None:
                    db.execute("DELETE FROM telemetry_state WHERE key > ? AND key < ? AND value < ?",
                               (f"{base}@", f"{base}@￿", cutoff))
                    if db.execute("INSERT OR IGNORE INTO telemetry_state(key, value) VALUES (?, ?)",
                                  (f"{base}@{day}", day)).rowcount:
                        count(db, day)

                self._write_or_defer(once)
        return bool(counted)

    @staticmethod
    def _rolling(db: sqlite3.Connection, key: str, now: datetime) -> bool:
        """At most once in any rolling 24 hours, shared by every process of the profile. A stamp in
        the future (a corrected clock) is moved back to now without counting."""
        row = db.execute("SELECT value FROM telemetry_state WHERE key = ?", (key,)).fetchone()
        last = _parse(row[0]) if row is not None else None
        if last is not None and last > now:
            db.execute("UPDATE telemetry_state SET value = ? WHERE key = ?", (stamp(now), key))
            return False
        if last is not None and now < last + ROLLING_DAY:
            return False
        db.execute("INSERT INTO telemetry_state(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET"
                   " value = excluded.value", (key, stamp(now)))
        return True

    def due(self, metric_name: str, now: datetime) -> bool:
        """Whether a rolling-day row would count now (lets a producer skip collecting it)."""
        with self._read() as db:
            row = db.execute("SELECT value FROM telemetry_state WHERE key = ?", (_STATE_KEYS[metric_name],)).fetchone()
        last = _parse(row[0]) if row is not None else None
        return last is None or last > now or now >= last + ROLLING_DAY

    def milestones(self) -> frozenset[str]:
        with self._read() as db:
            rows = db.execute("SELECT key FROM telemetry_state WHERE key LIKE 'milestone:%'").fetchall()
        return frozenset(str(r[0]).removeprefix("milestone:") for r in rows)

    def counters(self) -> list[tuple[str, str, dict[str, str], int, int]]:
        """(day, metric, dimensions, value, packaged) for every counter row, for inspection."""
        with self._read() as db:
            rows = db.execute("SELECT period_start, metric_name, dimensions_json, value, packaged_value"
                              " FROM counter_aggregates ORDER BY period_start, metric_name, dimensions_json").fetchall()
        return [(str(r[0]), str(r[1]), json.loads(r[2]), int(r[3]), int(r[4])) for r in rows]

    # -- packaging ---------------------------------------------------------------------------------

    def package_due(self, now: datetime) -> list[Path]:
        """Package every pending period at most once per UTC day, export the outbox, prune history."""
        self.drain(BUSY)
        with self._write() as db:
            created = db.execute("SELECT 1 FROM package_outbox WHERE substr(created_at, 1, 10) >= ? LIMIT 1",
                                 (now.date().isoformat(),)).fetchone()
            if created is None:
                while self._package(db, now):
                    pass
        exported = self._export(now)
        self._prune(now)
        return exported

    def _package(self, db: sqlite3.Connection, now: datetime) -> bool:
        head = db.execute("SELECT period_start, hermes_version, os_family, architecture, install_method"
                          " FROM counter_aggregates WHERE value > packaged_value ORDER BY period_start,"
                          " hermes_version, os_family, architecture, install_method LIMIT 1").fetchone()
        if head is None:
            return False
        day, resource = str(head[0]), {c: str(head[c]) for c in _RESOURCE}
        where = ("period_start = ? AND hermes_version = ? AND os_family = ? AND architecture = ?"
                 " AND install_method = ?")
        key = (day, *(resource[c] for c in _RESOURCE))
        rows = db.execute(f"SELECT metric_name, dimensions_json, value - packaged_value FROM counter_aggregates"
                          f" WHERE {where} AND value > packaged_value ORDER BY metric_name, dimensions_json",
                          key).fetchall()
        start = datetime.fromisoformat(day).replace(tzinfo=UTC)
        payload = {
            "schema_version": m.SCHEMA_VERSION, "package_id": str(uuid.uuid4()), "install_id": self._install_id(db),
            "period_start": stamp(start), "period_end": stamp(start + timedelta(days=1)), "generated_at": stamp(now),
            "resource": dict(sorted(resource.items())),
            "metrics": [{"name": str(r[0]), "type": "counter", "dimensions": json.loads(r[1]), "value": int(r[2])}
                        for r in rows],
        }
        db.execute("INSERT INTO package_outbox(package_id, period_start, period_end, payload_json, created_at)"
                   " VALUES (?, ?, ?, ?, ?)", (payload["package_id"], payload["period_start"], payload["period_end"],
                                               _compact(payload), payload["generated_at"]))
        # The data high-water mark: a window never opens beneath a package that already exists.
        db.execute("INSERT INTO consent_marks(name, stamp) VALUES ('data', ?) ON CONFLICT(name) DO UPDATE SET"
                   " stamp = MAX(stamp, excluded.stamp)", (payload["period_end"],))
        db.execute(f"UPDATE counter_aggregates SET packaged_value = value WHERE {where}", key)
        return True

    def _export(self, now: datetime) -> list[Path]:
        with self._read() as db:
            rows = db.execute("SELECT package_id, payload_json FROM package_outbox WHERE exported_at IS NULL"
                              " ORDER BY created_at, package_id").fetchall()
        exported = []
        for package_id, payload in rows:
            path = self.outbox / f"{package_id}.json"
            temporary = path.with_suffix(".tmp")
            descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                handle.write(_compact(json.loads(payload)))
            temporary.replace(path)
            with self._write() as db:
                db.execute("UPDATE package_outbox SET exported_at = ? WHERE package_id = ? AND exported_at IS NULL",
                           (stamp(now), package_id))
            exported.append(path)
        return exported

    def _prune(self, now: datetime) -> None:
        """Drop exported history past the retention window; a settled package keeps only its file."""
        cutoff = now - timedelta(days=HISTORY_DAYS)
        with self._read() as db:
            old = [str(r[0]) for r in db.execute("SELECT package_id FROM package_outbox WHERE exported_at IS NOT NULL"
                                                 " AND exported_at < ?", (stamp(cutoff),))]
        for package_id in old:
            (self.outbox / f"{package_id}.json").unlink(missing_ok=True)
        with self._write() as db:
            db.execute("UPDATE package_outbox SET payload_json = '' WHERE exported_at IS NOT NULL"
                       " AND send_state IN ('sent', 'rejected') AND payload_json != ''")
            db.executemany("DELETE FROM package_outbox WHERE package_id = ?", [(p,) for p in old])
            db.execute("DELETE FROM counter_aggregates WHERE period_start < ? AND value = packaged_value AND NOT EXISTS"
                       " (SELECT 1 FROM package_outbox WHERE exported_at IS NULL"
                       " AND substr(package_outbox.period_start, 1, 10) = counter_aggregates.period_start)",
                       (cutoff.date().isoformat(),))

    # -- consent windows ---------------------------------------------------------------------------

    def reconcile(self, send: bool, now: datetime) -> None:
        """Record the observed send consent (`main`'s `reconcile_send_consent`, the only writer of
        windows): open a window, confirm the open one up to *now*, or close it at its last confirmed
        moment. Idempotent; a clock that jumps forward advances the observation by 30 days at most."""
        with self._write() as db:
            raw = stamp(now)
            current = raw
            previous = db.execute("SELECT stamp FROM consent_marks WHERE name = 'obs'").fetchone()
            if previous is not None and (last := _parse(previous[0])) is not None:
                current = min(raw, stamp(last + MAX_OBS_ADVANCE))
            db.execute("INSERT INTO consent_marks(name, stamp) VALUES ('obs', ?) ON CONFLICT(name) DO UPDATE SET"
                       " stamp = MAX(stamp, excluded.stamp)", (current,))
            marks = {str(r[0]): str(r[1]) for r in db.execute("SELECT name, stamp FROM consent_marks")}
            obs, data = marks["obs"], marks.get("data")
            open_row = db.execute("SELECT rowid FROM send_consent_windows WHERE closed_at IS NULL").fetchone()
            if send and open_row is None:
                opened = max(x for x in (obs, data) if x is not None)
                db.execute("INSERT INTO send_consent_windows(opened_at, last_confirmed_at) VALUES (?, ?)",
                           (opened, opened))
            elif send:
                db.execute("UPDATE send_consent_windows SET last_confirmed_at = MAX(last_confirmed_at, ?)"
                           " WHERE rowid = ?", (obs, open_row[0]))
            elif open_row is not None:
                db.execute("UPDATE send_consent_windows SET closed_at = MIN(last_confirmed_at, ?) WHERE rowid = ?",
                           (raw, open_row[0]))

    # -- the sender's queue ------------------------------------------------------------------------

    def claim(self, now: datetime, seen: set[str]) -> Claim | Unusable | None:
        """The next consented, due package, leased to this caller (or None)."""
        with self._write() as db:
            exclude = f" AND package_id NOT IN ({','.join('?' * len(seen))})" if seen else ""
            row = db.execute(
                "SELECT package_id, payload_json, sent_install_id FROM package_outbox WHERE exported_at IS NOT NULL"
                " AND (send_state IS NULL OR send_state = 'pending') AND (next_attempt_at IS NULL OR next_attempt_at"
                f" <= ?) AND {_CONSENTED} AND send_attempts < ?{exclude} ORDER BY created_at, package_id LIMIT 1",
                (stamp(now), MAX_SEND_ATTEMPTS, *sorted(seen))).fetchone()
            if row is None:
                return None
            package_id, package = str(row[0]), _package_of(str(row[1]))
            if package is None:
                db.execute("UPDATE package_outbox SET send_state = 'rejected', last_error = ? WHERE package_id = ?",
                           ("payload has no usable install_id", package_id))
                return Unusable(package_id)
            token = str(uuid.uuid4())
            db.execute("UPDATE package_outbox SET send_state = 'pending', send_attempts = send_attempts + 1,"
                       " next_attempt_at = ?, claim_token = ?, sent_install_id = ? WHERE package_id = ?",
                       (stamp(now + CLAIM_LEASE), token, row[2] or package["install_id"], package_id))
        if row[2]:
            package["install_id"] = row[2]   # the id a first attempt froze: every resend is byte-identical
        return Claim(package_id, body(package), token)

    def renew(self, claim: Claim, now: datetime) -> bool:
        """Re-assert the lease right before a POST; False when another process took it over."""
        with self._write() as db:
            return db.execute(
                "UPDATE package_outbox SET next_attempt_at = ? WHERE package_id = ? AND claim_token = ?"
                " AND (send_state IS NULL OR send_state = 'pending') AND next_attempt_at > ?",
                (stamp(now + CLAIM_LEASE), claim.package_id, claim.token, stamp(now))).rowcount == 1

    def settle(self, claim: Claim, **columns: str | None) -> None:
        """Write the claim's outcome, only while this claim still holds the row."""
        assignments = ", ".join(f"{name} = ?" for name in columns)
        with self._write() as db:
            db.execute(f"UPDATE package_outbox SET {assignments} WHERE package_id = ? AND claim_token = ?"
                       " AND (send_state IS NULL OR send_state = 'pending')",
                       (*columns.values(), claim.package_id, claim.token))

    def sends(self) -> list[tuple[str, str | None, int]]:
        """(package id, send state, attempts) per package, for inspection."""
        with self._read() as db:
            rows = db.execute("SELECT package_id, send_state, send_attempts FROM package_outbox"
                              " ORDER BY created_at, package_id").fetchall()
        return [(str(r[0]), r[1], int(r[2])) for r in rows]


def consent_answered(home: Path, send: bool, now: datetime | None = None) -> None:
    """A consent surface wrote an answer: record the send window's edge at once (`main`'s
    `_record_send_consent_change`, unconditional: a send key already false may still have an open
    window). Never blocks the surface on bookkeeping: the next flush reconciles again."""
    try:
        MetricsStore(home).reconcile(send, now or datetime.now(UTC))
    except (sqlite3.Error, OSError):
        logger.warning("Shared-metrics consent change not recorded", exc_info=True)


def _package_of(payload: str) -> JsonObject | None:
    """A stored package that names an install id, else None (the row is rejected, never retried)."""
    try:
        package = parse_object(payload)
    except NotJson:
        return None
    named = package.get("install_id")
    return package if isinstance(named, str) and named.strip() else None


def body(package: JsonObject) -> bytes:
    """The exact bytes sent: the package, `indent=2`, keys sorted (a resend is byte-identical)."""
    return json.dumps(package, indent=2, sort_keys=True).encode("utf-8")


@dataclass(frozen=True, slots=True)
class Claim:
    package_id: str
    body: bytes
    token: str


@dataclass(frozen=True, slots=True)
class Unusable:
    package_id: str


@dataclass(frozen=True, slots=True)
class Response:
    status: int
    retry_after: str | None
    text: str


type Post = Callable[[str, bytes], Response]


def post(endpoint: str, payload: bytes) -> Response:
    """POST one package with urllib (what `main` sends it with). Raises on transport failure, never
    on an HTTP status."""
    headers = {"Content-Type": "application/json", "User-Agent": USER_AGENT}
    data = payload
    if len(payload) > GZIP_OVER:
        data = gzip.compress(payload, mtime=0)   # mtime 0: two sends of one package are byte-identical
        headers["Content-Encoding"] = "gzip"
    request = urllib.request.Request(endpoint, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as reply:
            return Response(reply.status, reply.headers.get("Retry-After"), reply.read(2048).decode("utf-8", "replace"))
    except urllib.error.HTTPError as error:
        retry = error.headers.get("Retry-After") if error.headers else None
        return Response(error.code, retry, error.read(2048).decode("utf-8", "replace") if error.fp else "")


def retry_after(value: str | None, default: Seconds) -> Seconds:
    """Seconds from a `Retry-After` (delta seconds or an HTTP date), clamped to 1 s .. 1 day."""
    if not value:
        return default
    text = value.strip()
    try:
        seconds = float(text)
    except ValueError:
        try:
            when = parsedate_to_datetime(text)
        except (TypeError, ValueError):
            return default
        seconds = when.timestamp() - time.time()
    return Seconds(max(1.0, min(float(int(seconds)), 86_400.0)))


@dataclass
class Outcome:
    sent: int = 0
    rejected: int = 0
    deferred: int = 0


class Sender:
    """One bounded pass over the outbox; `consented` is re-read before every package, so turning
    `send` off stops the pass before its next package."""

    def __init__(self, store: MetricsStore, endpoint: str, consented: Callable[[], bool], *, post: Post = post,
                 now: Clock = lambda: datetime.now(UTC), wait: Callable[[Seconds], bool] = lambda s: False) -> None:
        self._store, self._endpoint, self._consented = store, endpoint, consented
        self._post, self._now, self._wait = post, now, wait

    def run(self) -> Outcome:
        outcome, seen = Outcome(), set[str]()
        for _ in range(PACKAGES_PER_PASS):
            if not self._consented():
                self._store.reconcile(False, self._now())
                break
            claimed = self._store.claim(self._now(), seen)
            if claimed is None:
                break
            seen.add(claimed.package_id)
            if isinstance(claimed, Unusable):
                outcome.rejected += 1
                continue
            result = self._send(claimed)
            setattr(outcome, result, getattr(outcome, result) + 1)
        return outcome

    def _send(self, claim: Claim) -> str:
        reason = "attempts exhausted"
        for attempt in range(1, MAX_ATTEMPTS + 1):
            if not self._store.renew(claim, self._now()):
                return "deferred"
            try:
                reply = self._post(self._endpoint, claim.body)
            except (OSError, http.client.HTTPException, ValueError) as error:   # offline, DNS, TLS, a bad URL
                reason = f"{type(error).__name__}: {error}"
            else:
                if reply.status == 202:
                    self._store.settle(claim, send_state="sent", sent_at=stamp(self._now()), last_error=None)
                    return "sent"
                if reply.status in PERMANENT:
                    logger.warning("Telemetry package %s rejected with HTTP %s; not retrying", claim.package_id,
                                   reply.status)
                    error = f"HTTP {reply.status}: {reply.text[:400]}"
                    self._store.settle(claim, send_state="rejected", last_error=error)
                    return "rejected"
                if reply.status == 429:
                    return self._defer(claim, retry_after(reply.retry_after, FAILURE_BACKOFF), "rate limited")
                reason = f"HTTP {reply.status}"
            if attempt < MAX_ATTEMPTS and self._wait(Seconds(random.uniform(0, 5 ** (attempt - 1)))):
                break   # the owner is stopping: leave the rest for a later pass
        return self._defer(claim, FAILURE_BACKOFF, reason)

    def _defer(self, claim: Claim, delay: Seconds, reason: str) -> str:
        retry_at = self._now() + timedelta(seconds=max(1, delay))
        self._store.settle(claim, send_state="pending", next_attempt_at=stamp(retry_at), last_error=reason[:500])
        return "deferred"


class Metrics:
    """A profile's recorder (`hermes.core.metrics.Recorder`). Every row is dropped while the
    profile's config.yaml has collection off, read again for each row, so an opt-out stops counting
    at once. `flush` (after a turn, at exit) packages what is due and runs one send pass at a time
    on the recorder's own `Background`; `close` waits a bounded time for that pass."""

    def __init__(self, home: Path, resource: m.Resource, *, now: Clock = lambda: datetime.now(UTC),
                 post: Post = post, install_age: Callable[[], Seconds | None] = lambda: None,
                 census: Census | None = None, started: EpochSeconds | None = None) -> None:
        self.home, self.resource = home, resource
        self._now, self._post, self._install_age, self._census = now, post, install_age, census
        self._started = started   # when this process started, for `hermes.startup.latency`
        self._ready: set[str] = set()
        self._store: MetricsStore | None = None
        self._owner = Background("shared-metrics")
        self._job: Job | None = None
        self._milestones: set[str] | None = None

    def consent(self) -> m.Consent:
        try:
            return m.Consent.parse(read_tree(config_yaml(self.home)))
        except (FileNotFoundError, Unreadable):
            return m.Consent.parse({})

    def store(self) -> MetricsStore:
        if self._store is None:
            self._store = MetricsStore(self.home)
        return self._store

    def due(self, metric_name: str) -> bool:
        """Whether a rolling-day row would count now (a producer skips collecting one that would not)."""
        return self.consent().enabled and self.store().due(metric_name, self._now())

    def record(self, metric: m.Metric) -> None:
        if not self.consent().enabled:
            return
        try:
            store, now = self.store(), self._now()
            store.record(metric, self.resource, now)
            reached = [name for name in metric.milestones() if name not in self._reached(store)]
            if reached:
                age = m.install_age_bucket(self._install_age())
                for name in reached:
                    store.record(m.InstallMilestone(age, name), self.resource, now)
                    self._reached(store).add(name)
        except (sqlite3.Error, OSError):
            logger.warning("Shared metric %s not recorded", metric.NAME, exc_info=True)

    def activate(self) -> None:
        """A consented session started: the install's `hermes.client.active` (once per rolling day),
        and with the day's first one the configuration snapshot and the off-default census."""
        if not self.consent().enabled:
            return
        self.record(m.ClientActive())
        if self._census is None or not self.due(m.InstallSnapshot.NAME):
            return
        snapshot, settings = self._census()
        self.record(snapshot)
        for row in settings:
            self.record(row)

    def client_ready(self, surface: m.StartupSurface, elapsed: Millis, launch: str) -> None:
        """A client's own launch-to-ready measurement (the terminal UI, the desktop), once per surface and
        client launch in this process; the launch id is only a latch key, never recorded."""
        key = f"{surface}:{launch[:128]}"
        if key in self._ready or elapsed < 0:
            return
        self._ready.add(key)
        self.record(m.StartupLatency(m.startup_bucket(elapsed), surface))

    def slash_command(self, typed: str, surface: m.Surface) -> None:
        """A person typed a slash command; *typed* is its metric name (`hermes.slash.dispatch`'s `counted`)."""
        self.record(m.SlashCommand(m.name_token(typed), surface))

    def ready(self, surface: m.StartupSurface, at: EpochSeconds) -> None:
        """*surface* became usable at *at*: `hermes.startup.latency` from the process's start, once
        per surface and process."""
        if surface in self._ready or self._started is None:
            return
        self._ready.add(surface)
        self.record(m.StartupLatency(m.startup_bucket(Millis(round(max(0.0, at - self._started) * 1000))),
                                     surface))

    def _reached(self, store: MetricsStore) -> set[str]:
        if self._milestones is None:
            self._milestones = set(store.milestones())
        return self._milestones

    def flush(self) -> None:
        """Observe the consent edge, package what is due, and start a send pass when sending is on.
        A profile that never opted in and has no store gets none created."""
        consent = self.consent()
        if self._store is None and not consent.send and not store_path(self.home).exists():
            return
        try:
            store, now = self.store(), self._now()
            store.reconcile(consent.send, now)
            if consent.enabled:
                store.package_due(now)
        except (sqlite3.Error, OSError):
            logger.warning("Shared-metrics packaging failed", exc_info=True)
            return
        if consent.send and (self._job is None or self._job.done()):
            try:
                self._job = self._owner.thread("send", self._pass, consent.endpoint)
            except Closed:
                return

    def _pass(self, stop: Stop, endpoint: str) -> None:
        def consented() -> bool:
            now = self.consent()
            return now.send and now.endpoint == endpoint and not stop.stopped

        try:
            Sender(self.store(), endpoint, consented, post=self._post, now=self._now, wait=stop.wait).run()
        except (sqlite3.Error, OSError):
            logger.warning("Shared-metrics send pass failed", exc_info=True)

    def close(self, timeout: Seconds = EXIT_WAIT) -> None:
        """Write deferred rows, package what is due, give the send pass *timeout* to finish, then stop it
        (a package it had not settled is sent by a later pass)."""
        if self._store is not None:
            try:
                self._store.drain()
            except sqlite3.Error:
                logger.warning("Deferred shared metrics not written", exc_info=True)
        # The exit flush, collection on or off: the consent edge is observed (a process that only saw
        # "no" still closes the window), and what this process counted is packaged and offered once more.
        self.flush()
        if self._job is not None:
            self._job.wait(timeout)
        self._owner.close(Seconds(1.0))
