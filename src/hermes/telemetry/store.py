"""The profile's shared-metrics store: counters by UTC day, the packages made from them, and the
consent windows that decide which packages may leave.

`HERMES_HOME/telemetry/shared_metrics/metrics.sqlite3` (directory 0700, file 0600) with `outbox/`
beside it holding each exported package as `<package_id>.json`. The tables, columns, state keys and
package layout are `main`'s (`hermes_cli/observability/shared_metrics.py`, store schema "2",
package schema `hermes.shared_metrics.v4`), so `main` and this build read and write the same store:
a home moved back to `main` sends what this build counted, and the reverse. Rows of counters this
build does not know are left for `main` to package.

Every write is one IMMEDIATE transaction; concurrent processes of a profile serialize on SQLite's
lock. A write that cannot take the lock within the busy timeout waits in memory and runs before the
next write of this `Store` (`main` defers the same way), so a busy store never stalls the caller.
"""

import dataclasses
import enum
import json
import logging
import os
import sqlite3
import uuid
from collections.abc import Callable, Generator, Mapping
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Final, NewType

from hermes.core.fs import atomic_write
from hermes.core.units import Millis, millis
from hermes.telemetry import contract as c
from hermes.telemetry import desktop
from hermes.telemetry.contract import SUMS, Counter, Metric

logger = logging.getLogger(__name__)

PACKAGE_SCHEMA: Final = f"{c.NAMESPACE}.shared_metrics.v4"
STORE_SCHEMA: Final = "2"
RETENTION: Final = timedelta(days=30)
ACTIVE_INTERVAL: Final = timedelta(hours=24)
BUSY_TIMEOUT_MS: Final = millis(250)
SCHEMA_BUSY_TIMEOUT_MS: Final = millis(5_000)
DEFERRED_MAX: Final = 1_024
ACTIVE_STATE_KEY: Final = "client_active_recorded_at"
MILESTONE_PREFIX: Final = "milestone:"
DAILY_ONCE_PREFIX: Final = "daily_once:"
InstallId = NewType("InstallId", str)
"""The profile's random install id (a UUID): the only identity a package carries."""
PackageId = NewType("PackageId", str)

_RESOURCE_COLUMNS: Final = ("hermes_version", "os_family", "architecture", "install_method")
_BUSY: Final = frozenset({sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED})

COUNTERS: Final[Mapping[Metric, type[Counter]]] = {
    cls.METRIC: cls for cls in (
        c.ClientActive, c.SetupCompleted, c.SlashCommandUse, c.StartupLatency, c.InstallMilestone, c.TaskStarted,
        c.TaskFinished, c.TaskDuration, c.SessionCount, c.ModelRoute, c.ModelTokens, c.UpdateRun,
        desktop.DesktopFeatureUse,
        desktop.DesktopFriction, desktop.DesktopOnboarding, desktop.DesktopModeUse, desktop.DesktopLongFrames,
        desktop.DesktopConnections, desktop.DesktopConnectionSwitch)
}

_SCHEMA = (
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
_SEND_COLUMNS = (("sent_at", "TEXT"), ("send_state", "TEXT"), ("send_attempts", "INTEGER NOT NULL DEFAULT 0"),
                 ("next_attempt_at", "TEXT"), ("last_error", "TEXT"), ("sent_install_id", "TEXT"),
                 ("claim_token", "TEXT"))
_CONSENT_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS send_consent_windows (
        opened_at TEXT NOT NULL, last_confirmed_at TEXT NOT NULL, closed_at TEXT)""",
    """CREATE TABLE IF NOT EXISTS consent_marks (
        name TEXT PRIMARY KEY CHECK (name IN ('obs', 'data')), stamp TEXT NOT NULL)""",
)
_MIGRATE_V1 = (
    "ALTER TABLE counter_aggregates RENAME TO counter_aggregates_v1",
    _SCHEMA[0],
    """INSERT INTO counter_aggregates(period_start, metric_name, hermes_version, os_family, architecture,
        install_method, dimensions_json, value, packaged_value)
       SELECT period_start, metric_name, hermes_version, 'unknown', 'unknown', 'unknown', dimensions_json, value,
        packaged_value FROM counter_aggregates_v1""",
    "DROP TABLE counter_aggregates_v1",
)
_INCREMENT = """INSERT INTO counter_aggregates(period_start, metric_name, hermes_version, os_family, architecture,
        install_method, dimensions_json, value, packaged_value) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)
    ON CONFLICT(period_start, metric_name, hermes_version, os_family, architecture, install_method, dimensions_json)
    DO UPDATE SET value = value + excluded.value"""
_SET_STATE = ("INSERT INTO telemetry_state(key, value) VALUES (?, ?)"
              " ON CONFLICT(key) DO UPDATE SET value = excluded.value")


class UnsupportedStore(RuntimeError):
    """The store was written by a newer build with a schema this one does not know."""


def utc_now() -> datetime:
    return datetime.now(UTC)


def stamp(moment: datetime) -> str:
    """`main`'s timestamp spelling: ISO-8601 in UTC with a `Z`."""
    return moment.astimezone(UTC).isoformat().replace("+00:00", "Z")


def parse_stamp(text: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return None if parsed.tzinfo is None else parsed.astimezone(UTC)


def compact(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


@dataclass(frozen=True, slots=True)
class Resource:
    """The client a package describes: version, OS family, architecture, install method (closed)."""

    hermes_version: str
    os_family: str
    architecture: str
    install_method: str

    def columns(self) -> tuple[str, str, str, str]:
        return self.hermes_version, self.os_family, self.architecture, self.install_method


@dataclass(frozen=True, slots=True)
class Row:
    """One row to add: a counter, the client it belongs to, the UTC day, and the amount (1, or a sum)."""

    counter: Counter
    resource: Resource
    day: date
    amount: int = 1

    def __post_init__(self) -> None:
        if self.amount < 1 or (self.amount != 1 and self.counter.METRIC not in SUMS):
            raise ValueError(f"{self.counter.METRIC} takes no amount {self.amount}")


Write = Callable[[sqlite3.Connection], None]


def _private_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    path.chmod(0o700)


def parse_counter(metric: str, dimensions: object) -> Counter | None:
    """A stored row as this build's counter, or None when the metric is not one it records or the
    dimensions are not exactly its closed shape (a row `main` wrote in an older or newer shape)."""
    try:
        cls = COUNTERS[Metric.from_wire(metric)]
    except (KeyError, ValueError):
        return None
    fields = {f.name: f.type for f in dataclasses.fields(cls)}
    if not isinstance(dimensions, dict) or set(dimensions) != set(fields):
        return None
    try:
        return cls(**{name: _value(fields[name], raw) for name, raw in dimensions.items()})
    except (TypeError, ValueError):
        return None


def _value(kind: object, raw: object) -> object:
    if not isinstance(raw, str):
        raise TypeError(raw)
    return kind(raw) if isinstance(kind, type) and issubclass(kind, enum.StrEnum) else raw


class Store:
    """One profile's store. Cheap to make; every call opens its own connection."""

    def __init__(self, home: Path, *, now: Callable[[], datetime] = utc_now) -> None:
        root = home / "telemetry" / "shared_metrics"
        self.root = root
        self.database = root / "metrics.sqlite3"
        self.outbox = root / "outbox"
        self.now = now
        self._deferred: list[Write] = []
        _private_dir(root)
        _private_dir(self.outbox)
        if not self.database.exists():
            os.close(os.open(self.database, os.O_CREAT | os.O_WRONLY, 0o600))
        self.database.chmod(0o600)
        self._ensure_schema()

    # -- connections -----------------------------------------------------------------------------------

    @contextmanager
    def connection(self, *, busy_timeout_ms: Millis = BUSY_TIMEOUT_MS) -> Generator[sqlite3.Connection]:
        """An autocommit connection (each statement its own transaction unless `transaction` is used)."""
        with closing(sqlite3.connect(self.database, timeout=busy_timeout_ms / 1000, isolation_level=None)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute(f"PRAGMA busy_timeout={busy_timeout_ms}")
            yield conn

    @contextmanager
    def transaction(self, *, busy_timeout_ms: Millis = BUSY_TIMEOUT_MS) -> Generator[sqlite3.Connection]:
        """One IMMEDIATE write transaction, committed on success and rolled back on error."""
        with self.connection(busy_timeout_ms=busy_timeout_ms) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
            except BaseException:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
            conn.execute("COMMIT")

    def write(self, write: Write) -> None:
        """Run *write* (after any deferred ones) in one transaction; a busy store keeps them for later."""
        pending, self._deferred = [*self._deferred, write], []
        try:
            with self.transaction() as conn:
                for item in pending:
                    item(conn)
        except sqlite3.OperationalError as error:
            if error.sqlite_errorcode not in _BUSY:
                self._deferred = pending[:-1][-DEFERRED_MAX:]
                raise
            self._deferred = pending[-DEFERRED_MAX:]
            logger.debug("shared-metrics store busy; %d writes wait for the next one", len(self._deferred))

    def drain(self, *, busy_timeout_ms: Millis = SCHEMA_BUSY_TIMEOUT_MS) -> bool:
        """Write what waited (process exit, packaging). True when nothing waits any more."""
        if not self._deferred:
            return True
        pending, self._deferred = self._deferred, []
        try:
            with self.transaction(busy_timeout_ms=busy_timeout_ms) as conn:
                for item in pending:
                    item(conn)
        except sqlite3.OperationalError as error:
            if error.sqlite_errorcode not in _BUSY:
                raise
            self._deferred = [*pending, *self._deferred][-DEFERRED_MAX:]
            return False
        return True

    def _ensure_schema(self) -> None:
        with self.transaction(busy_timeout_ms=SCHEMA_BUSY_TIMEOUT_MS) as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS telemetry_state (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            row = conn.execute("SELECT value FROM telemetry_state WHERE key = 'schema_version'").fetchone()
            version = None if row is None else str(row["value"])
            if version == "1":
                for statement in _MIGRATE_V1:
                    conn.execute(statement)
                version = STORE_SCHEMA
            if version is not None and version != STORE_SCHEMA:
                raise UnsupportedStore(f"shared-metrics store schema {version}")
            for statement in _SCHEMA:
                conn.execute(statement)
            present = {str(r["name"]) for r in conn.execute("PRAGMA table_info(package_outbox)")}
            for column, declaration in _SEND_COLUMNS:
                if column not in present:
                    conn.execute(f"ALTER TABLE package_outbox ADD COLUMN {column} {declaration}")
            for statement in _CONSENT_SCHEMA:
                conn.execute(statement)
            conn.execute(_SET_STATE, ("schema_version", STORE_SCHEMA))

    # -- identity and state ----------------------------------------------------------------------------

    @staticmethod
    def install_id(conn: sqlite3.Connection) -> InstallId:
        """The profile's random install id, made by the first row ever recorded."""
        query = "SELECT value FROM telemetry_state WHERE key = 'install_id'"
        row = conn.execute(query).fetchone()
        if row is None:
            conn.execute("INSERT OR IGNORE INTO telemetry_state(key, value) VALUES ('install_id', ?)",
                         (str(uuid.uuid4()),))
            row = conn.execute(query).fetchone()
        return InstallId(str(row["value"]))

    def state(self, key: str) -> str | None:
        with self.connection() as conn:
            row = conn.execute("SELECT value FROM telemetry_state WHERE key = ?", (key,)).fetchone()
        return None if row is None else str(row["value"])

    def latched(self, prefix: str) -> frozenset[str]:
        with self.connection() as conn:
            rows = conn.execute("SELECT key FROM telemetry_state WHERE key LIKE ?", (f"{prefix}%",)).fetchall()
        return frozenset(str(r["key"])[len(prefix):] for r in rows)

    # -- recording -------------------------------------------------------------------------------------

    @staticmethod
    def _add(conn: sqlite3.Connection, row: Row) -> None:
        Store.install_id(conn)
        conn.execute(_INCREMENT, (row.day.isoformat(), row.counter.METRIC.wire, *row.resource.columns(),
                                  compact(row.counter.dimensions()), row.amount))

    def record(self, counter: Counter, resource: Resource, amount: int = 1) -> None:
        """Add to today's (UTC) row."""
        row = Row(counter, resource, self.now().date(), amount)
        self.write(lambda conn: self._add(conn, row))

    def record_once_per_interval(self, state_key: str, counter: Counter, resource: Resource,
                                 interval: timedelta = ACTIVE_INTERVAL) -> bool:
        """At most once in any rolling *interval*, across processes. A stamp in the future (the clock
        was corrected backwards) is replaced by now without counting, so it cannot silence a whole
        extra interval."""
        moment = self.now()
        recorded: list[bool] = []

        def write(conn: sqlite3.Connection) -> None:
            found = conn.execute("SELECT value FROM telemetry_state WHERE key = ?", (state_key,)).fetchone()
            last = None if found is None else parse_stamp(str(found["value"]))
            if last is not None and last > moment:
                conn.execute(_SET_STATE, (state_key, stamp(moment)))
                return
            if last is not None and moment < last + interval:
                return
            self._add(conn, Row(counter, resource, moment.date()))
            conn.execute(_SET_STATE, (state_key, stamp(moment)))
            recorded.append(True)

        with self.transaction() as conn:
            write(conn)
        return bool(recorded)

    def record_once_ever(self, state_key: str, counter: Counter, resource: Resource) -> bool:
        moment = self.now()
        with self.transaction() as conn:
            inserted = conn.execute("INSERT INTO telemetry_state(key, value) VALUES (?, ?) ON CONFLICT(key) DO NOTHING",
                                    (state_key, stamp(moment))).rowcount
            if inserted:
                self._add(conn, Row(counter, resource, moment.date()))
        return bool(inserted)

    def record_once_per_day(self, counter: Counter, resource: Resource) -> bool:
        """At most once per UTC day per dimension set (`surface` excluded): one latch row per day, so
        no clock order can count a day twice; latches older than the local history are pruned."""
        today = self.now().date()
        dims = {k: v for k, v in counter.dimensions().items() if k != "surface"}
        base = f"{DAILY_ONCE_PREFIX}{counter.METRIC.wire}:{compact(dims)}"
        recorded: list[bool] = []

        def write(conn: sqlite3.Connection) -> None:
            day, cutoff = today.isoformat(), (today - RETENTION).isoformat()
            # An older build kept one overwritten latch per dimension set: carry its day over, then drop it.
            conn.execute("INSERT OR IGNORE INTO telemetry_state(key, value)"
                         " SELECT ? || '@' || value, value FROM telemetry_state WHERE key = ?", (base, base))
            conn.execute("DELETE FROM telemetry_state WHERE key = ? OR (key > ? AND key < ? AND value < ?)",
                         (base, f"{base}@", f"{base}@￿", cutoff))
            if conn.execute("INSERT OR IGNORE INTO telemetry_state(key, value) VALUES (?, ?)",
                            (f"{base}@{day}", day)).rowcount:
                self._add(conn, Row(counter, resource, today))
                recorded.append(True)

        self.write(write)
        return bool(recorded)

    def record_day_once(self, state_key: str, day: date, rows: list[tuple[Counter, int]], resource: Resource,
                        window_days: int) -> None:
        """One finished day's rows, in that day's period, once per profile and day (`main`'s rollup
        state: a JSON list of reported days within *window_days*)."""
        oldest = (self.now().date() - timedelta(days=window_days)).isoformat()

        def write(conn: sqlite3.Connection) -> None:
            found = conn.execute("SELECT value FROM telemetry_state WHERE key = ?", (state_key,)).fetchone()
            try:
                state = json.loads(found["value"]) if found is not None else {}
            except ValueError:
                state = {}
            days = [d for d in (state.get("days", []) if isinstance(state, dict) else [])
                    if isinstance(d, str) and d >= oldest]
            if day.isoformat() in days:
                conn.execute(_SET_STATE, (state_key, compact({"days": days})))
                return
            for counter, amount in rows:
                self._add(conn, Row(counter, resource, day, amount))
            conn.execute(_SET_STATE, (state_key, compact({"days": sorted([*days, day.isoformat()])})))

        self.write(write)

    # -- packaging -------------------------------------------------------------------------------------

    def package_if_due(self) -> list[Path]:
        """Make every pending package at most once per UTC day, then export the outbox and prune."""
        self.drain(busy_timeout_ms=BUSY_TIMEOUT_MS)
        moment = self.now()
        with self.transaction() as conn:
            made_today = conn.execute("SELECT 1 FROM package_outbox WHERE substr(created_at, 1, 10) >= ? LIMIT 1",
                                      (moment.date().isoformat(),)).fetchone()
            if made_today is None:
                while self._package(conn, moment):
                    pass
        exported = self._export()
        self._prune()
        return exported

    def package_now(self) -> list[Path]:
        """Package everything pending regardless of the daily gate (`hermes` diagnostics and tests)."""
        moment = self.now()
        with self.transaction() as conn:
            while self._package(conn, moment):
                pass
        return self._export()

    _KNOWN = tuple(m.wire for m in COUNTERS)
    _KNOWN_SQL = ",".join("?" for _ in _KNOWN)

    def _package(self, conn: sqlite3.Connection, moment: datetime) -> bool:
        """Package the oldest pending (day, client) group of this build's counters. False when none."""
        head = conn.execute(
            f"""SELECT period_start, hermes_version, os_family, architecture, install_method FROM counter_aggregates
                WHERE value > packaged_value AND metric_name IN ({self._KNOWN_SQL})
                ORDER BY period_start, hermes_version, os_family, architecture, install_method LIMIT 1""",
            self._KNOWN).fetchone()
        if head is None:
            return False
        period, resource = str(head["period_start"]), tuple(str(head[k]) for k in _RESOURCE_COLUMNS)
        rows = conn.execute(
            f"""SELECT metric_name, dimensions_json, value, packaged_value FROM counter_aggregates
                WHERE period_start = ? AND hermes_version = ? AND os_family = ? AND architecture = ?
                  AND install_method = ? AND value > packaged_value AND metric_name IN ({self._KNOWN_SQL})
                ORDER BY metric_name, dimensions_json""", (period, *resource, *self._KNOWN)).fetchall()
        metrics: dict[tuple[str, str], dict[str, object]] = {}
        for row in rows:
            counter = parse_counter(str(row["metric_name"]), json.loads(row["dimensions_json"]))
            if counter is None:
                # Not this build's shape (written by another build): settled here, never sent.
                logger.info("shared-metrics row %s has dimensions this build does not send", row["metric_name"])
                continue
            key = (counter.METRIC.wire, compact(counter.dimensions()))
            delta = int(row["value"]) - int(row["packaged_value"])
            if key in metrics:
                metrics[key]["value"] = int(str(metrics[key]["value"])) + delta
            else:
                metrics[key] = {"name": key[0], "type": "counter", "dimensions": counter.dimensions(), "value": delta}
        if metrics:
            start = datetime.fromisoformat(period).replace(tzinfo=UTC)
            payload = {
                "schema_version": PACKAGE_SCHEMA, "package_id": str(uuid.uuid4()), "install_id": self.install_id(conn),
                "period_start": stamp(start), "period_end": stamp(start + timedelta(days=1)),
                "generated_at": stamp(moment), "resource": dict(zip(_RESOURCE_COLUMNS, resource, strict=True)),
                "metrics": list(metrics.values()),
            }
            conn.execute("INSERT INTO package_outbox(package_id, period_start, period_end, payload_json, created_at)"
                         " VALUES (?, ?, ?, ?, ?)", (payload["package_id"], payload["period_start"],
                                                    payload["period_end"], compact(payload), payload["generated_at"]))
            # The data high-water mark: a consent window can never open underneath packages that exist.
            conn.execute("INSERT INTO consent_marks(name, stamp) VALUES ('data', ?)"
                         " ON CONFLICT(name) DO UPDATE SET stamp = MAX(stamp, excluded.stamp)",
                         (payload["period_end"],))
        for row in rows:
            conn.execute(
                """UPDATE counter_aggregates SET packaged_value = value WHERE period_start = ? AND metric_name = ?
                   AND hermes_version = ? AND os_family = ? AND architecture = ? AND install_method = ?
                   AND dimensions_json = ?""", (period, row["metric_name"], *resource, row["dimensions_json"]))
        return True

    def _export(self) -> list[Path]:
        with self.connection() as conn:
            rows = conn.execute("SELECT package_id, payload_json FROM package_outbox WHERE exported_at IS NULL"
                                " ORDER BY created_at, package_id").fetchall()
        exported = []
        for row in rows:
            path = self.outbox / f"{row['package_id']}.json"
            atomic_write(path, compact(json.loads(row["payload_json"])), mode=0o600, follow_symlinks=False)
            with self.connection() as conn:
                conn.execute("UPDATE package_outbox SET exported_at = ? WHERE package_id = ? AND exported_at IS NULL",
                             (stamp(self.now()), row["package_id"]))
            exported.append(path)
        return exported

    def _prune(self) -> None:
        """Drop exported packages and settled counters older than the local history (30 days)."""
        cutoff = self.now() - RETENTION
        with self.connection() as conn:
            old = [str(r["package_id"]) for r in conn.execute(
                "SELECT package_id FROM package_outbox WHERE exported_at IS NOT NULL AND exported_at < ?",
                (stamp(cutoff),))]
        removable = []
        for package_id in old:
            try:
                (self.outbox / f"{package_id}.json").unlink(missing_ok=True)
            except OSError as error:
                logger.warning("cannot prune shared-metrics package %s: %s", package_id, error)
                continue
            removable.append(package_id)
        with self.transaction() as conn:
            # A package the ingest accepted or refused is never sent again; its outbox file is the copy.
            conn.execute("UPDATE package_outbox SET payload_json = '' WHERE exported_at IS NOT NULL"
                         " AND send_state IN ('sent', 'rejected') AND payload_json != ''")
            for package_id in removable:
                conn.execute("DELETE FROM package_outbox WHERE package_id = ? AND exported_at IS NOT NULL"
                             " AND exported_at < ?", (package_id, stamp(cutoff)))
            conn.execute(
                """DELETE FROM counter_aggregates WHERE period_start < ? AND value = packaged_value AND NOT EXISTS (
                     SELECT 1 FROM package_outbox WHERE exported_at IS NULL
                       AND substr(package_outbox.period_start, 1, 10) = counter_aggregates.period_start)""",
                (cutoff.date().isoformat(),))

    # -- inspection ------------------------------------------------------------------------------------

    def counters(self) -> list[tuple[str, str, dict[str, str], int, int]]:
        """(day, metric, dimensions, value, packaged) for every row, in order (`hermes` diagnostics, tests)."""
        with self.connection() as conn:
            rows = conn.execute("SELECT period_start, metric_name, dimensions_json, value, packaged_value FROM"
                                " counter_aggregates ORDER BY period_start, metric_name, dimensions_json").fetchall()
        return [(str(r[0]), str(r[1]), json.loads(r[2]), int(r[3]), int(r[4])) for r in rows]


__all__ = ["COUNTERS", "PACKAGE_SCHEMA", "InstallId", "PackageId", "Resource", "Row", "Store", "UnsupportedStore",
           "compact", "parse_counter", "parse_stamp", "stamp", "utc_now"]
