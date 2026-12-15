"""The scheduler: a loop that owns nothing the stores do not hold.

Each pass reads the job file and the ledger, decides per job what is due (`policy.decide`), books
missed occurrences, claims the one to run, and hands each claim to `execute`, which starts it with a
compare-and-set, renews its lease while it runs, and finishes it with another. Any number of
schedulers may serve one home: the ledger admits one claim per occurrence, and a stale holder is
fenced out by the reclaim's new row id. The loop sleeps until the earliest next occurrence, never
longer than a minute, and recomputes from the wall clock after every wake, so a clock jump or a
suspended machine is noticed within a minute and handled by policy.

Derived fields (`next_run_at`, `last_run_at`, `last_status`, `repeat.completed`, ...) are written
back to `jobs.json` for display and for `main`; nothing here reads them as truth except
`next_run_at` as the lower bound of what is owed and an interval's phase.
"""
import contextlib
import logging
import os
import threading
import time
import uuid
from collections.abc import Callable, Generator
from dataclasses import dataclass, field
from datetime import tzinfo

from hermes.core import fs, proc
from hermes.core.clock import Instant
from hermes.core.estop import Gate
from hermes.core.json import JsonObject
from hermes.core.owner import Background, Stop
from hermes.core.profiles import ownership
from hermes.core.units import Seconds, seconds
from hermes.cron.failure import Cause, Failure
from hermes.cron.ledger import Claimed, Delivery, Execution, Ledger, Owner, Source, Status
from hermes.cron.policy import MISSED, catches_up, decide, grace_seconds
from hermes.cron.record import Job, Loaded, decode_all
from hermes.cron.run import Result
from hermes.tools.scheduling import cancellation, removal
from hermes.tools.scheduling import jobs as jobfile
from hermes.tools.scheduling.runs import host_liveness
from hermes.tools.scheduling.schedule import Once, next_after, occurrences

log = logging.getLogger("hermes.cron")

MAX_SLEEP = 60.0
MAX_COUNTED = 1000
SEND_GRACE = seconds(60.0)     # a run finished this long ago with no send started was orphaned
RESEND_WINDOW = seconds(86400.0)  # older orphans are left as they are: their news is stale
MAX_KEPT = 1000          # execution rows the ledger keeps per home (`main`'s retention)
UNKNOWN_REASON = ("Scheduler restarted after this execution's owner exited before a durable terminal state; "
                  "whether side effects ran is unknown.")


@dataclass(frozen=True, slots=True)
class Settings:
    catch_up_missed: bool = True
    lease_ttl: float = 300.0       # a holder silent this long has lapsed, alive or not
    beat_every: float = 30.0
    dead_after: float = 60.0       # a holder whose process is gone has lapsed after this much silence
    silent_ceiling: float = 7200.0  # a running holder silent this long is settled unknown even if alive


Liveness = Callable[[Owner], proc.Verdict]


def this_process() -> Owner:
    me = proc.ProcessId.current()
    return Owner(uuid.uuid4().hex, os.getpid(), me.start_ticks)


@dataclass(frozen=True, slots=True)
class Fire:
    job: Job
    execution: Execution


@dataclass(frozen=True, slots=True)
class Plan:
    """What one pass decided for one job, before any write."""

    job: Job
    run: Instant | None                 # the occurrence to claim
    missed: tuple[Instant, ...]         # never booked, to book missed (one collapsed row)
    abandon: tuple[Execution, ...]      # lapsed claims to close as missed
    reason: str
    upcoming: Instant | None
    limit: int | None = None            # the most runs the ledger may hold for the job (`repeat`)
    spent: bool = False                 # `repeat` is used up: the job is completed
    manual: str | None = None           # a run-now request to take (`manual_run_at`)
    retry: Instant | None = None        # a silent re-run due now (`unreachable_retry.at`)


@dataclass(frozen=True, slots=True)
class Outcome:
    """One result, with the delivery context of the occurrence that produced it."""

    result: Result
    manual: bool = False      # a run-now is never silently retried
    document: str = ""
    execution: str | None = None

    @property
    def status(self) -> Status:
        return Status.COMPLETED if self.result.ok else Status.FAILED


INFLIGHT_FLOOR = seconds(30 * 60.0)   # `main`'s `_INFLIGHT_MIN_ALLOWANCE_MINUTES`


class Inflight:
    """The runs this process has claimed, from the claim to their last write (delivery and record
    included). A restart when idle waits for them (`main`'s `get_restart_wait_cron_counts`, #60432),
    except a run going longer than its allowance: the larger of *floor* (`cron.inflight_max_minutes`)
    and twice the job's interval, fixed when it is claimed. That run is wedged and the restart is its
    remedy (`main` 69266ecb42).

    `close` is the restart's verdict: it waits for a pass that is claiming, so once it returns every
    claim is counted here and no pass claims again. Thread-safe: the scheduler's thread claims, runs end
    on their own threads, the gateway reads and closes from its loop."""

    def __init__(self, floor: Seconds = INFLIGHT_FLOOR) -> None:
        self.floor = floor
        self._lock = threading.Lock()
        self._claims = threading.Lock()
        self._closed = False
        self._runs: dict[str, tuple[Fire, Instant, float]] = {}

    @contextlib.contextmanager
    def claiming(self) -> Generator[bool]:
        """Held for one pass's claims; False once closed (the pass must claim nothing)."""
        with self._claims:
            yield not self._closed

    def close(self) -> None:
        with self._claims:
            self._closed = True

    def begin(self, fire: Fire, now: Instant) -> None:
        with self._lock:
            self._runs[fire.execution.id] = (fire, now, self.allowance(fire.job, now))

    def end(self, fire: Fire) -> None:
        with self._lock:
            self._runs.pop(fire.execution.id, None)

    def awaited(self, now: Instant) -> list[Fire]:
        """The runs a restart waits for: every run claimed and not ended, less the wedged."""
        with self._lock:
            runs = list(self._runs.values())
        return [fire for fire, started, allowance in runs if now - started <= allowance]

    def allowance(self, job: Job, now: Instant) -> float:
        """`main`'s: the floor, or twice the gap between the job's next two fires when that is larger."""
        first = next_after(job.schedule, job.zone, now)
        second = None if first is None else next_after(job.schedule, job.zone, first)
        interval = 0.0 if first is None or second is None else second - first
        return max(self.floor, 2.0 * interval)


Runner = Callable[[Job, Execution, threading.Event], Outcome]
Recover = Callable[[Job, Execution], Outcome | None]
"""A finished, never-sent run -> what it would have delivered (None: nothing to send)."""
Deliverer = Callable[[Job, Outcome], tuple[Delivery, tuple[str, ...]]]
LATE_TOLERANCE = 300.0   # `main`'s `_LATE_DISPATCH_TOLERANCE_SECONDS`


def dispatch_stamp(job: Job, slot: Instant, now: Instant) -> JsonObject:
    """`main`'s `last_dispatch` for a recurring job's scheduled run (scheduled against actual, #99879):
    `on_time` within 5 minutes, `late` within the job's grace, `catch_up` past it. `hermes cron list`
    and `cron status` show it."""
    if isinstance(job.schedule, Once):
        return {}
    lateness = max(0.0, float(now - slot))
    grace = grace_seconds(job.schedule, job.zone, now, job.grace_minutes)
    kind = "catch_up" if lateness > grace else "late" if lateness > LATE_TOLERANCE else "on_time"
    return {"last_dispatch": {"scheduled_at": slot.at(job.zone).isoformat(),
                              "dispatched_at": now.at(job.zone).isoformat(),
                              "lateness_seconds": round(lateness, 1), "kind": kind}}


@dataclass
class Scheduler:
    store: jobfile.Store
    ledger: Ledger
    owner: Owner
    zone: tzinfo
    settings: Settings = field(default_factory=Settings)
    alive: Liveness = host_liveness
    clock: Callable[[], Instant] = Instant.now
    inflight: Inflight = field(default_factory=Inflight)
    gate: Gate | None = None
    """`hermes pause` (the emergency stop): while it holds a pass books, claims and sweeps no scheduled occurrence
    (`main`'s tick returns before dispatch, cron/scheduler_tick.py) and runs already going are left to finish; a run
    a person or a webhook asked for still runs (`main` runs `hermes cron run` and a webhook's `cron_job` route at
    once, outside the tick: an operator's override, 95fd5d6816)."""

    def paused(self) -> bool:
        return self.gate is not None and self.gate.held()

    # --- liveness ---------------------------------------------------------------------------------

    def lapsed(self, row: Execution, now: Instant) -> bool:
        silent = now - row.heard
        if row.owner.process_id == self.owner.process_id:
            return False
        if silent > (self.settings.silent_ceiling if row.status is Status.RUNNING else self.settings.lease_ttl):
            return True
        return silent > self.settings.dead_after and self.alive(row.owner) is proc.Verdict.OTHER

    def sweep(self, now: Instant) -> None:
        """A running occurrence whose holder is gone is settled unknown; it is never run again."""
        if ownership.marker(self.store.home):
            return
        try:
            removal.expire(self.store, now.epoch)
        except (OSError, jobfile.StoreError) as error:
            log.warning("Cannot settle pending routine removals: %s", error)
        for row in self.ledger.open_rows():
            settled = row.status is Status.RUNNING and self.lapsed(row, now) and self.ledger.settle(
                row, UNKNOWN_REASON, now)
            if settled:
                log.warning("cron: execution %s of job %s settled unknown (holder gone)", row.id, row.job_id)

    # --- one pass ---------------------------------------------------------------------------------

    def load(self) -> Loaded:
        return decode_all(self.store.read().entries, self.zone)

    def tick(self, now: Instant) -> tuple[list[Fire], Instant | None]:
        """Book what was missed, claim what is due; the claims to run and the next wake. While paused only the
        run-now requests are taken: what falls due meanwhile is owed when the pause lifts and the catch-up policy
        decides it then, as for any time the scheduler was not running."""
        if self.paused():
            plans, _ = self.plan(now)
            return self.requested(plans, now), None
        self.sweep(now)
        plans, wake = self.plan(now)
        return self.commit(plans, now), wake

    def requested(self, plans: list[Plan], now: Instant) -> list[Fire]:
        """Only the run-now requests of *plans* (`hermes cron run`, a webhook's `cron_job` route), also where a
        due occurrence would have taken the request's place."""
        return [fire for planned in plans
                if (stamp := planned.manual if planned.run is None else planned.job.manual) is not None
                and (fire := self._run_now(planned.job, stamp, now)) is not None]

    def plan(self, now: Instant) -> tuple[list[Plan], Instant | None]:
        """Read the job file and the ledger and decide, per job, what to book and what to claim.
        Writes nothing: a plan may be committed late, by a process that stalled in between."""
        if ownership.marker(self.store.home):
            return [], None
        loaded = self.load()
        for bad in loaded.unreadable:
            log.warning("cron: jobs.json entry %d (%s) not scheduled: %s", bad.index, bad.id or "no id", bad)
        open_by_job: dict[str, list[Execution]] = {}
        for row in self.ledger.open_rows():
            open_by_job.setdefault(row.job_id, []).append(row)
        plans: list[Plan] = []
        wake: Instant | None = None
        for job in loaded.jobs.values():
            if not job.runnable:
                continue
            planned = self._plan_job(job, now, open_by_job.get(job.id, []))
            plans.append(planned)
            if planned.upcoming is not None and (wake is None or planned.upcoming < wake):
                wake = planned.upcoming
        return plans, wake

    def commit(self, plans: list[Plan], now: Instant) -> list[Fire]:
        """Each write a compare-and-set, so a stale plan books nothing twice and claims nothing taken."""
        fires: list[Fire] = []
        for planned in plans:
            if ownership.marker(self.store.home):
                break
            job = planned.job
            if planned.spent:
                self._patch(job, {"enabled": False, "state": "completed", "next_run_at": None})
                continue
            for row in planned.abandon:
                self.ledger.abandon(row, planned.reason or f"{MISSED}1 (claim abandoned)", now)
            if planned.missed:
                self.ledger.miss(job.id, planned.missed[-1], planned.reason, self.owner, now)
            dispatched: JsonObject = {}
            if planned.run is not None:
                got = self.ledger.claim(job.id, planned.run, Source.TICK.value, self.owner, now, self.lapsed,
                                        planned.limit)
                if isinstance(got, Claimed):
                    fires.append(Fire(job, got.execution))
                    dispatched = dispatch_stamp(job, planned.run, now)
            if planned.retry is not None:
                got = self.ledger.claim(job.id, planned.retry, Source.RETRY.value, self.owner, now, self.lapsed)
                if isinstance(got, Claimed):
                    fires.append(Fire(job, got.execution))
            if planned.manual is not None and (fire := self._run_now(job, planned.manual, now)) is not None:
                fires.append(fire)
            self._advance(job, planned.upcoming, dispatched)
        return fires

    def _run_now(self, job: Job, stamp: str, now: Instant) -> Fire | None:
        if not self._take_request(job, stamp):
            return None
        got = self.ledger.claim(job.id, None, Source.TICK.value, self.owner, now, self.lapsed)
        return Fire(job, got.execution)

    def _take_request(self, job: Job, stamp: str) -> bool:
        """Remove the run-now request from the job file, under its lock: the process that removes
        it runs it, so two schedulers never both do. The parked slot goes back to `next_run_at`."""
        with self.store.editing() as entries:
            current = entries.find(job.id)
            if current is None or current.get("manual_run_at") != stamp:
                return False
            taken = {k: v for k, v in current.items() if k not in ("manual_run_at", "manual_run_restore_at")}
            if current.get("next_run_at") == stamp:
                taken["next_run_at"] = current.get("manual_run_restore_at")
            entries.put(taken)
            return True

    def _owed(self, job: Job, now: Instant) -> tuple[list[Instant], Instant | None]:
        """Occurrences owed up to *now* (oldest first) and the first one after *now*."""
        last = self.ledger.last_scheduled(job.id)
        if isinstance(job.schedule, Once):
            at = job.schedule.at
            if job.state.value == "completed" or (last is not None and last >= at):
                return [], None
            return ([at], None) if at <= now else ([], at)
        floor = job.next_run_at if job.next_run_at is not None else (job.created_at or now)
        cursor = floor - seconds(1e-6) if job.next_run_at is not None else floor
        if last is not None and last > cursor:
            cursor = last
        due: list[Instant] = []
        for at in occurrences(job.schedule, job.zone, cursor, now, job.phase):
            due.append(at)
            if len(due) >= MAX_COUNTED:
                tail = list(occurrences(job.schedule, job.zone, max(at, now - seconds(3 * 86400.0)), now, job.phase))
                due += tail[-1:]
                break
        return due, next_after(job.schedule, job.zone, max(now, cursor), job.phase)

    def _plan_job(self, job: Job, now: Instant, open_rows: list[Execution]) -> Plan:
        limit = None
        # A one-shot runs its one instant at most once by its claim; a re-armed one-shot (a new
        # instant, `repeat.completed` reset) must not be held back by the earlier run's row.
        times, done = job.repeat.times, job.repeat.completed
        if times is not None and not isinstance(job.schedule, Once):
            ran = self.ledger.runs(job.id)
            if max(ran, done) >= times:
                return Plan(job, None, (), (), "", None, spent=True)
            limit = times - max(0, done - ran)
        due, upcoming = self._owed(job, now)
        stale = [r for r in open_rows if r.status is Status.CLAIMED and r.scheduled is not None
                 and self.lapsed(r, now)]
        live = [r for r in open_rows if r not in stale and not self.lapsed(r, now)]
        manual = job.manual if not live else None   # a request made while a run goes waits for it
        due = sorted({*due, *(r.scheduled for r in stale if r.scheduled is not None)})
        if job.hold_until is not None and due and due[-1] < job.hold_until:
            # The provider's usage window is closed: nothing runs before it opens, and each slot it
            # covers is booked missed, never dropped (`main` b680dcd5d4 parks `next_run_at` instead).
            until = job.hold_until.isoformat()
            reason = f"{MISSED}{len(due)} (held: the provider's usage window is closed until {until})"
            return Plan(job, None, tuple(due), (), reason, upcoming, limit)
        if not due:
            retry = job.rung.at if job.rung is not None and job.rung.at <= now and not live else None
            return Plan(job, None, (), (), "", upcoming, limit, manual=manual, retry=retry)
        grace = grace_seconds(job.schedule, job.zone, now, job.grace_minutes)
        catch_up = catches_up(job.schedule, job.catch_up, job.grace_minutes, self.settings.catch_up_missed)
        decision = decide(due, now, grace, catch_up, busy=bool(live), next_run=upcoming)
        stale_at = {r.scheduled: r for r in stale}
        return Plan(job, decision.run, tuple(at for at in decision.missed if at not in stale_at),
                    tuple(stale_at[at] for at in decision.missed if at in stale_at), decision.reason, upcoming, limit,
                    manual=manual if decision.run is None else None)

    def _advance(self, job: Job, upcoming: Instant | None, dispatched: JsonObject) -> None:
        if isinstance(job.schedule, Once):
            if upcoming is None and job.state.value != "completed":
                self._patch(job, {"next_run_at": None})
            return
        text = None if upcoming is None else upcoming.at(job.zone).isoformat()
        if job.stored.get("next_run_at") != text or dispatched:
            self._patch(job, {"next_run_at": text, **dispatched})

    def _patch(self, job: Job, updates: JsonObject) -> bool:
        """Write derived fields, unless the user changed the job's schedule meanwhile."""
        with self.store.editing() as entries:
            current = entries.find(job.id)
            if current is None or current.get("schedule") != job.stored_schedule:
                return False
            merged = {**current, **updates}
            if merged != current:
                entries.put(merged)
            return True

    # --- running a claim --------------------------------------------------------------------------

    def _run(self, fire: Fire, runner: Runner, deliverer: Deliverer | None) -> None:
        try:
            self.execute(fire, runner, deliverer)
        finally:
            self.inflight.end(fire)

    def execute(self, fire: Fire, runner: Runner, deliverer: Deliverer | None = None) -> Outcome | None:
        """Start the claimed occurrence, run it while renewing the lease, finish it. None when the
        claim was lost before it started (fenced) or the job was paused or removed meanwhile."""
        row = fire.execution
        now = self.clock()
        # Checking on both sides matters: even opening the job file prepares
        # local directories, and a transfer can happen during the read.
        loaded = None if ownership.marker(self.store.home) else self.load()
        if loaded is None or ownership.marker(self.store.home):
            # A transferred claim still owned by this live process would never lapse.
            # Only settle our unstarted slot, never a replacement owner's claim.
            self.ledger.abandon(row, "profile runs elsewhere", now)
            return None
        current = loaded.jobs.get(fire.job.id)
        if self._cancelled(current or fire.job, row):
            return None
        if current is None or not current.runnable:
            self.ledger.cancel(row.id, "job paused or removed before the run started", now)
            return None
        if not self.ledger.start(row.id, now):
            log.info("cron: claim %s for job %s was taken over before it started", row.id, fire.job.id)
            return None
        lost = threading.Event()
        with Background(f"cron:{row.id}") as jobs:  # closing it stops the lease renewal and joins it
            jobs.thread("lease", self._renew, row, lost)
            try:
                outcome = runner(current, row, lost)
            except Exception as error:  # a runner bug must still end the occurrence
                log.exception("cron: job %s crashed", fire.job.id)
                failure = Failure(Cause.ERROR, f"{type(error).__name__}: {error}")
                outcome = Outcome(Result("", failure), manual=row.scheduled is None, execution=row.id)
        if self._cancelled(current, row):
            return None
        finished = self.ledger.finish(row.id, outcome.status, outcome.result.error, None, self.clock())
        cancellation.clear(self.store.cron_dir, row)
        # Finish work already underway. Leave new sends to the active backend's
        # recovery pass and never overwrite its schedule with this run's snapshot.
        if ownership.marker(self.store.home):
            return outcome
        if not finished:
            log.warning("cron: execution %s of job %s lost its claim while running", row.id, fire.job.id)
        delivered = self._deliver(current, row, outcome, deliverer) if finished and deliverer else None
        self._record(current, row, outcome, delivered)
        return outcome

    def _deliver(self, job: Job, row: Execution, outcome: Outcome, deliverer: Deliverer
                 ) -> tuple[Delivery, tuple[str, ...]] | None:
        """Delivery has its own record, `delivery_outcome`: NULL -> `queued` before the first send,
        `queued` -> the result after. A crash in between leaves `queued`: maybe sent, so never sent
        again, and shown as such."""
        if not self.ledger.set_delivery(row.id, None, Delivery.QUEUED.value):
            return None
        try:
            got = deliverer(job, outcome)
        except Exception as error:  # a courier bug is this delivery's failure, never the run's
            log.exception("cron: delivering job %s failed", job.id)
            got = Delivery.FAILED, (f"{type(error).__name__}: {error}",)
        self.ledger.set_delivery(row.id, Delivery.QUEUED.value, got[0].value)
        return got

    def _cancelled(self, job: Job, row: Execution) -> bool:
        reason = cancellation.reason(self.store.cron_dir, row)
        if reason is None:
            return False
        now = self.clock()
        if self.ledger.cancel(row.id, reason, now):
            self._stamp(job, row, {"last_run_at": now.at(job.zone).isoformat(), "last_status": "cancelled",
                                   "last_error": f"Cancelled: {reason}"})
        cancellation.clear(self.store.cron_dir, row)
        return True

    def _renew(self, stop: Stop, row: Execution, lost: threading.Event) -> None:
        # The cancellation file is cheap to poll. Keep the original, slower
        # cadence for SQLite writes and wait interruptibly on shutdown.
        beat = time.monotonic() + self.settings.beat_every
        while not stop.wait(seconds(max(0.0, min(0.25, beat - time.monotonic())))):
            if cancellation.reason(self.store.cron_dir, row) is not None:
                lost.set()
                return
            if time.monotonic() < beat:
                continue
            if not self.ledger.beat(row.id, self.clock()):
                lost.set()
                return
            beat = time.monotonic() + self.settings.beat_every

    def _record(self, job: Job, row: Execution, outcome: Outcome,
                delivered: tuple[Delivery, tuple[str, ...]] | None = None) -> None:
        now = self.clock()
        ok = outcome.status is Status.COMPLETED
        failed_send = delivered is not None and delivered[0] is Delivery.FAILED
        updates: JsonObject = {"last_run_at": now.at(job.zone).isoformat(),
                                   "last_status": "error" if not ok else "delivery_failed" if failed_send else "ok",
                                   "last_error": outcome.result.error}
        if delivered is not None:
            updates["last_delivery_error"] = "; ".join(delivered[1])[:2000] or None
            updates["last_run_silent"] = delivered[0] is Delivery.SUPPRESSED and ok
        updates["failure_streak"] = 0 if ok else job.failure_streak + 1
        if not ok:
            updates["last_failure"] = {"at": updates["last_run_at"], "detail": outcome.result.error}
        self._stamp(job, row, updates)

    def _stamp(self, job: Job, row: Execution, updates: JsonObject) -> None:
        if row.scheduled is None and job.manual_prompt:
            updates["manual_run_prompt"] = None
        if row.scheduled is not None and row.source != Source.RETRY:   # a re-run spends no `repeat` (c84ef16384)
            done = max(job.repeat.completed + 1, self.ledger.runs(job.id))
            kept = job.stored.get("repeat")   # merged opaquely: keys this build does not know survive
            updates["repeat"] = {**(kept if isinstance(kept, dict) else {"times": job.repeat.times}), "completed": done}
            if isinstance(job.schedule, Once) or (job.repeat.times is not None and done >= job.repeat.times):
                updates |= {"enabled": False, "state": "completed", "next_run_at": None}
        self._patch(job, updates)

    # --- the loop ---------------------------------------------------------------------------------

    def _heartbeat(self, *, success: bool) -> None:
        """`main`'s liveness markers, which `hermes cron status`, the cronjob tool and `main` read:
        `cron/ticker_heartbeat` (`<epoch> <pid>`) each pass, `cron/ticker_last_success` when it worked."""
        if ownership.marker(self.store.home):
            return
        now = time.time()
        with contextlib.suppress(OSError):
            fs.atomic_write(self.store.cron_dir / "ticker_heartbeat", f"{now} {os.getpid()}", mode=0o600)
            if success:
                fs.atomic_write(self.store.cron_dir / "ticker_last_success", str(now), mode=0o600)

    def unsent(self, now: Instant) -> list[Execution]:
        """Runs that finished (completed or failed) at least `SEND_GRACE` ago and whose send never
        started (`delivery_outcome` still NULL): their process died between the two writes."""
        rows = self.ledger.history(None, MAX_KEPT)
        return [r for r in rows if r.status in (Status.COMPLETED, Status.FAILED) and r.delivery is None
                and r.finished_at is not None and SEND_GRACE <= now - r.finished_at <= RESEND_WINDOW]

    def redeliver(self, now: Instant, recover: Recover, deliverer: Deliverer) -> int:
        """Send what a dead process finished but never sent, once: the send is taken with the same
        NULL -> `queued` compare-and-set a live run takes, so two schedulers (or the late owner) cannot
        both send it. A run whose outcome is `unknown` is never sent (it may have half-happened)."""
        return self.redeliver_rows(self.unsent(now), recover, deliverer)

    def redeliver_rows(self, rows: list[Execution], recover: Recover, deliverer: Deliverer) -> int:
        """`redeliver` for rows read earlier (a stale read is safe: every send is a compare-and-set)."""
        sent = 0
        if not rows or ownership.marker(self.store.home):
            return 0
        jobs = self.load().jobs
        for row in rows:
            job = jobs.get(row.job_id)
            outcome = recover(job, row) if job is not None else None
            if job is None or outcome is None:
                continue
            if ownership.marker(self.store.home):
                break
            log.info("cron: execution %s of job %s finished but was never sent; sending it now", row.id, job.id)
            if self._deliver(job, row, outcome, deliverer) is not None:
                sent += 1
        return sent

    def serve(self, runner: Runner, stop: threading.Event, wake: threading.Event | None = None,
              deliverer: Deliverer | None = None, recover: Recover | None = None) -> None:
        """Run passes until *stop*; *wake* (set when a job changes) cuts a sleep short. Each due run
        is a job of this loop's owner: at the end, any run still going is named in the log."""
        wake = wake or threading.Event()
        with Background("cron") as runs:
            while not stop.is_set():
                try:
                    with self.inflight.claiming() as open_:
                        if not open_:
                            break
                        fires, nxt = self.tick(self.clock())
                        for fire in fires:
                            self.inflight.begin(fire, self.clock())
                    if deliverer is not None and recover is not None and not self.paused():
                        self.redeliver(self.clock(), recover, deliverer)
                    self._heartbeat(success=True)
                except Exception:
                    log.exception("cron: tick failed")
                    fires, nxt = [], None
                    self._heartbeat(success=False)
                for fire in fires:
                    runs.thread(f"run:{fire.job.id}", lambda _stop, f=fire: self._run(f, runner, deliverer))
                delay = MAX_SLEEP if nxt is None else min(MAX_SLEEP, max(0.0, nxt - self.clock()) + 0.01)
                wake.wait(delay)
                wake.clear()
            runs.close(seconds(1.0))
