"""Send exported packages to the Nous telemetry service, and keep the consent windows that gate them.

The ingest's contract, as `main` speaks it (`hermes_cli/observability/shared_metrics_sender.py`):
`202` stored, the package is done; `400` malformed and `413` too large, never retried; `429` kept
and retried after `Retry-After` (1 s to 1 day, else 15 minutes); anything else (5xx, 403, 404, a
timeout, no network) kept and retried: three attempts in a pass with 1/5/25 s jittered backoff,
then 15 minutes. A package is given up after 25 attempts so a poisoned row cannot pin the queue.

One package is claimed at a time, right before it is sent: the claim writes a lease (300 s) into
`next_attempt_at` and a fresh `claim_token`, and every later write is compare-and-set on that token,
so a second process (or a suspended one that wakes) never settles a package it lost. Consent is
re-read before each package: turning sending off stops the rest of a pass.

Consent windows: sending may only carry a package whose whole period lies inside a window during
which sending was on. `reconcile` is the only writer: it opens a window when sending is observed on,
moves its last confirmed moment forward on each later observation, and closes it at that last
confirmed moment (never later than the closing observation) when sending is observed off. The
observation stamp cannot move more than 30 days in one step, so one glitched clock reading cannot
drag windows decades ahead.
"""

import gzip
import json
import logging
import random
import sqlite3
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Final, Literal

import httpx

from hermes.telemetry.store import InstallId, PackageId, Store, parse_stamp, stamp

logger = logging.getLogger(__name__)

DEFAULT_ENDPOINT: Final = "https://telemetry.nousresearch.com/v1/telemetry"
USER_AGENT: Final = "hermes-agent-shared-metrics/1"
REQUEST_TIMEOUT: Final = 30.0
ATTEMPTS_PER_PASS: Final = 3
GZIP_THRESHOLD: Final = 4096
PACKAGES_PER_PASS: Final = 20
CLAIM_LEASE: Final = timedelta(seconds=300)
FAILURE_BACKOFF: Final = timedelta(minutes=15)
MAX_SEND_ATTEMPTS: Final = 25
MAX_OBS_ADVANCE: Final = timedelta(days=30)
PERMANENT: Final = frozenset({400, 413})

# A package may go only if its whole period lies inside some window; an open window vouches only up
# to its last confirmed moment.
CONSENT_GATE: Final = """EXISTS (
    SELECT 1 FROM send_consent_windows w
    WHERE package_outbox.period_start >= w.opened_at
      AND package_outbox.period_end <= CASE WHEN w.closed_at IS NULL THEN w.last_confirmed_at ELSE w.closed_at END
)"""

Outcome = Literal["sent", "rejected", "deferred"]


def reconcile(conn: sqlite3.Connection, sending: bool, now: datetime) -> None:
    """Bring the windows in line with one observation of the send setting. Idempotent; call inside
    a write transaction."""
    raw = stamp(now)
    observed = raw
    previous = conn.execute("SELECT stamp FROM consent_marks WHERE name = 'obs'").fetchone()
    if previous is not None and (last := parse_stamp(str(previous[0]))) is not None:
        observed = min(observed, stamp(last + MAX_OBS_ADVANCE))
    conn.execute("INSERT INTO consent_marks(name, stamp) VALUES ('obs', ?)"
                 " ON CONFLICT(name) DO UPDATE SET stamp = MAX(stamp, excluded.stamp)", (observed,))
    marks = {str(name): str(value) for name, value in conn.execute("SELECT name, stamp FROM consent_marks")}
    obs, data = marks["obs"], marks.get("data")
    open_row = conn.execute("SELECT rowid FROM send_consent_windows WHERE closed_at IS NULL").fetchone()
    if sending:
        if open_row is None:
            opened = max(x for x in (obs, data) if x is not None)
            conn.execute("INSERT INTO send_consent_windows(opened_at, last_confirmed_at) VALUES (?, ?)",
                         (opened, opened))
        else:
            conn.execute("UPDATE send_consent_windows SET last_confirmed_at = MAX(last_confirmed_at, ?)"
                         " WHERE rowid = ?",
                         (obs, open_row[0]))
    elif open_row is not None:
        conn.execute("UPDATE send_consent_windows SET closed_at = MIN(last_confirmed_at, ?) WHERE rowid = ?",
                     (raw, open_row[0]))


def observe(store: Store, sending: bool) -> None:
    """`reconcile` in its own transaction, at the store's clock."""
    with store.transaction() as conn:
        reconcile(conn, sending, store.now())


@dataclass(frozen=True, slots=True)
class Response:
    status: int
    retry_after: str | None
    body: str


Post = Callable[[str, bytes, dict[str, str]], Response]


def post(endpoint: str, body: bytes, headers: dict[str, str]) -> Response:
    """POST one body; an HTTP status is an answer, a transport failure raises `httpx.TransportError`."""
    with httpx.Client(timeout=REQUEST_TIMEOUT, follow_redirects=False, trust_env=True) as client:
        response = client.post(endpoint, content=body, headers=headers)
        return Response(response.status_code, response.headers.get("Retry-After"), response.text[:2048])


def encode(payload_json: str, install_id: InstallId) -> tuple[bytes, dict[str, str]]:
    """The exact bytes and headers for one package: the stored payload with its frozen install id,
    pretty-printed with sorted keys, gzipped (mtime 0) above 4 KiB, so a resend is byte-identical."""
    payload = dict(json.loads(payload_json))
    payload["install_id"] = install_id
    body = json.dumps(payload, indent=2, sort_keys=True).encode("utf-8")
    headers = {"Content-Type": "application/json", "User-Agent": USER_AGENT}
    if len(body) > GZIP_THRESHOLD:
        body = gzip.compress(body, mtime=0)
        headers["Content-Encoding"] = "gzip"
    return body, headers


def retry_after(value: str | None, now: datetime) -> timedelta:
    """`Retry-After` as seconds or an HTTP date, clamped to 1 s .. 1 day; 15 minutes when absent or unreadable."""
    if value:
        text = value.strip()
        seconds: float | None = None
        if text.isdigit():
            seconds = float(text)
        else:
            try:
                seconds = (parsedate_to_datetime(text) - now).total_seconds()
            except (TypeError, ValueError):
                seconds = None
        if seconds is not None:
            return timedelta(seconds=max(1, min(int(seconds), 86_400)))
    return FAILURE_BACKOFF


@dataclass
class Pass:
    """What one pass did."""

    sent: int = 0
    rejected: int = 0
    deferred: int = 0


@dataclass(frozen=True, slots=True)
class _Claim:
    package_id: PackageId
    payload_json: str
    install_id: InstallId
    token: str


class Sender:
    """Sends a store's exported packages, one bounded pass at a time. *consented* is asked before
    every package (a withdrawal closes the consent window and ends the pass); *stopped* ends the pass
    without touching consent (the owner is closing); *sleep* waits between attempts."""

    def __init__(self, store: Store, endpoint: str, *, consented: Callable[[], bool],
                 post: Post = post, sleep: Callable[[float], object], jitter: Callable[[float], float] | None = None,
                 attempts: int = ATTEMPTS_PER_PASS, stopped: Callable[[], bool] = lambda: False) -> None:
        self._store = store
        self._endpoint = endpoint
        self._consented = consented
        self._post = post
        self._sleep = sleep
        self._jitter = jitter or (lambda ceiling: random.uniform(0, ceiling))
        self._attempts = attempts
        self._stopped = stopped

    def run(self) -> Pass:
        done = Pass()
        seen: set[str] = set()
        for _ in range(PACKAGES_PER_PASS):
            if self._stopped():
                break
            if not self._consented():
                logger.info("shared-metrics sending turned off; stopping the pass")
                observe(self._store, False)
                break
            try:
                claim = self._claim(seen)
            except sqlite3.OperationalError as error:
                logger.warning("cannot select shared-metrics packages: %s", error)
                break
            if claim is None:
                break
            if isinstance(claim, str):
                seen.add(claim)
                done.rejected += 1
                continue
            seen.add(claim.package_id)
            try:
                outcome = self._send(claim)
            except sqlite3.OperationalError as error:   # the store was busy: the lease lapses, a later pass retries
                logger.warning("shared-metrics package %s not settled: %s", claim.package_id, error)
                outcome = "deferred"
            setattr(done, outcome, getattr(done, outcome) + 1)
        return done

    def _claim(self, seen: set[str]) -> _Claim | str | None:
        """Claim the next eligible package; its id alone when it was unusable (marked rejected)."""
        now = self._store.now()
        exclusion = f" AND package_id NOT IN ({','.join('?' for _ in seen)})" if seen else ""
        with self._store.transaction() as conn:
            row = conn.execute(
                f"""SELECT package_id, payload_json, sent_install_id FROM package_outbox
                    WHERE exported_at IS NOT NULL AND (send_state IS NULL OR send_state = 'pending')
                      AND (next_attempt_at IS NULL OR next_attempt_at <= ?) AND {CONSENT_GATE}
                      AND send_attempts < ? {exclusion}
                    ORDER BY created_at, package_id LIMIT 1""",
                (stamp(now), MAX_SEND_ATTEMPTS, *sorted(seen))).fetchone()
            if row is None:
                return None
            package_id = PackageId(str(row["package_id"]))
            frozen = row["sent_install_id"]
            install_id = InstallId(str(frozen)) if frozen else self._freeze(conn, package_id, str(row["payload_json"]))
            if install_id is None:
                return package_id
            token = str(uuid.uuid4())
            conn.execute("UPDATE package_outbox SET send_state = 'pending', send_attempts = send_attempts + 1,"
                         " next_attempt_at = ?, claim_token = ? WHERE package_id = ?",
                         (stamp(now + CLAIM_LEASE), token, package_id))
            return _Claim(package_id, str(row["payload_json"]), install_id, token)

    @staticmethod
    def _freeze(conn: sqlite3.Connection, package_id: PackageId, payload_json: str) -> InstallId | None:
        """Record the install id this package will always be sent with, or reject an unusable row."""
        try:
            payload = json.loads(payload_json)
        except ValueError:
            payload = None
        install_id = payload.get("install_id") if isinstance(payload, dict) else None
        if not isinstance(install_id, str) or not install_id.strip():
            logger.warning("shared-metrics package %s cannot be sent: no usable payload", package_id)
            conn.execute("UPDATE package_outbox SET send_state = 'rejected', last_error = ? WHERE package_id = ?",
                         ("unusable payload", package_id))
            return None
        conn.execute("UPDATE package_outbox SET sent_install_id = ? WHERE package_id = ?", (install_id, package_id))
        return InstallId(install_id)

    def _mark(self, claim: _Claim, **columns: object) -> None:
        assignments = ", ".join(f"{name} = ?" for name in columns)
        with self._store.transaction() as conn:
            conn.execute(f"UPDATE package_outbox SET {assignments} WHERE package_id = ? AND claim_token = ?"
                         " AND (send_state IS NULL OR send_state = 'pending')",
                         (*columns.values(), claim.package_id, claim.token))

    def _renew(self, claim: _Claim) -> bool:
        """Re-assert the claim and extend its lease in one compare-and-set; False when it was lost."""
        now = self._store.now()
        with self._store.transaction() as conn:
            changed = conn.execute(
                "UPDATE package_outbox SET next_attempt_at = ? WHERE package_id = ? AND claim_token = ?"
                " AND (send_state IS NULL OR send_state = 'pending') AND next_attempt_at > ?",
                (stamp(now + CLAIM_LEASE), claim.package_id, claim.token, stamp(now))).rowcount
        return changed == 1

    def _defer(self, claim: _Claim, delay: timedelta, reason: str) -> Outcome:
        when = self._store.now() + max(delay, timedelta(seconds=1))
        self._mark(claim, send_state="pending", next_attempt_at=stamp(when), last_error=reason[:500])
        return "deferred"

    def _send(self, claim: _Claim) -> Outcome:
        body, headers = encode(claim.payload_json, claim.install_id)
        reason = "attempts exhausted"
        for attempt in range(1, self._attempts + 1):
            if not self._renew(claim):
                logger.info("shared-metrics claim on %s was lost; yielding", claim.package_id)
                return "deferred"
            try:
                response = self._post(self._endpoint, body, headers)
            except httpx.TransportError as error:
                reason = f"{type(error).__name__}: {error}"
            else:
                if response.status == 202:
                    self._mark(claim, send_state="sent", sent_at=stamp(self._store.now()), last_error=None)
                    return "sent"
                if response.status in PERMANENT:
                    logger.warning("telemetry package %s refused with HTTP %s; not retrying",
                                   claim.package_id, response.status)
                    self._mark(claim, send_state="rejected",
                               last_error=f"HTTP {response.status}: {response.body[:400]}")
                    return "rejected"
                if response.status == 429:
                    return self._defer(claim, retry_after(response.retry_after, self._store.now()), "rate limited")
                reason = f"HTTP {response.status}"
            if attempt < self._attempts:
                self._sleep(self._jitter(float(5 ** (attempt - 1))))
        return self._defer(claim, FAILURE_BACKOFF, reason)


__all__ = ["CONSENT_GATE", "DEFAULT_ENDPOINT", "GZIP_THRESHOLD", "MAX_SEND_ATTEMPTS", "USER_AGENT", "Pass", "Post",
           "Response", "Sender", "encode", "observe", "post", "reconcile", "retry_after"]
