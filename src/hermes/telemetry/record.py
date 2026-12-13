"""Recording and shipping for one profile: the gate every fact passes, and the daily package run.

`Telemetry(home, environ)` reads the profile's answer on each call (the file is the authority, so
an answer given in another process applies at once) and records nothing unless collection is on;
no directory or database is made for a profile that never opted in. Install milestones ride the
counters that reach them, once per install ever.

`ship(owner)` packages what is due (once per UTC day), observes the send setting for the consent
windows, and, when sending is on, starts one send pass on a thread the caller's `Background` owns;
a pass already running in this `Telemetry` is not doubled.
"""

import logging
import os
import sqlite3
import threading
import time
from collections.abc import Callable, Mapping
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Final, Protocol

import psutil

from hermes.core.config.store import ConfigStore, Unreadable
from hermes.core.owner import Background, Closed, Job, Stop
from hermes.core.units import EpochSeconds, Millis, millis, seconds
from hermes.telemetry import contract as c
from hermes.telemetry import desktop, names
from hermes.telemetry.consent import ONBOARDING_LATCHES, Consent, Policy
from hermes.telemetry.resource import resource
from hermes.telemetry.sender import Pass, Sender, observe
from hermes.telemetry.store import MILESTONE_PREFIX, Resource, Store, utc_now

logger = logging.getLogger(__name__)


class Named(Protocol):
    """A slash registry command (`hermes.slash.SlashCommand`): only its canonical name is read."""

    @property
    def name(self) -> str: ...


ACTIVE_KEY: Final = "client_active_recorded_at"
FRICTION_DAILY_CAP: Final = 50

# counter -> the milestones it reaches, each latched once per install.
_MILESTONES: Final[dict[type[c.Counter], Callable[[c.Counter], tuple[c.Milestone, ...]]]] = {
    c.TaskStarted: lambda d: tuple(m for m, hit in (
        (c.Milestone.FIRST_TASK_STARTED, True),
        (c.Milestone.FIRST_GATEWAY_MESSAGE, isinstance(d, c.TaskStarted) and d.platform != "none"),
        (c.Milestone.FIRST_SCHEDULED_TASK,
         isinstance(d, c.TaskStarted) and d.entrypoint is c.Entrypoint.SCHEDULED_TASK)) if hit),
    c.TaskFinished: lambda d: (c.Milestone.FIRST_TASK_SUCCESS,)
    if isinstance(d, c.TaskFinished) and d.outcome is c.TaskOutcome.SUCCESS else (),
    c.SetupCompleted: lambda _d: (c.Milestone.SETUP_COMPLETED,),
    c.SessionCount: lambda d: (c.Milestone.FIRST_LONG_SESSION,) if isinstance(d, c.SessionCount) and d.turn_count_bucket
    not in (c.Size.N0, c.Size.N1, c.Size.N2, c.Size.N3_TO_5) else (),
}


def first_session_at(home: Path) -> float | None:
    """When the profile's first conversation started (its install age), from `state.db`, read-only;
    None when none is stored yet."""
    path = home / "state.db"
    if not path.exists():
        return None
    try:
        with sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=1.0) as conn:
            row = conn.execute("SELECT MIN(started_at) FROM sessions").fetchone()
    except sqlite3.Error:
        return None
    return float(row[0]) if row and isinstance(row[0], int | float) else None


class Telemetry:
    """One profile's shared metrics. *now* is the store's clock (a test passes its own)."""

    def __init__(self, home: Path, environ: Mapping[str, str], *, now: Callable[[], datetime] = utc_now) -> None:
        self.home = home
        self.environ = environ
        self.now = now
        self._store: Store | None = None
        self._resource: Resource | None = None
        self._sending: Job | None = None
        self._lock = threading.Lock()
        self._launches: set[tuple[c.StartupSurface, str]] = set()
        self._friction: dict[tuple[date, desktop.FrictionKind, desktop.FrictionDetail], int] = {}

    # -- the answer ------------------------------------------------------------------------------------

    def _raw(self) -> dict[str, object]:
        try:
            return ConfigStore(self.home).user()
        except (Unreadable, OSError):
            return {}

    def consent(self) -> Consent:
        return Consent.of(self._raw())

    def policy(self) -> Policy:
        return Policy.of(self._raw())

    def enabled(self) -> bool:
        return self.policy().enabled

    @property
    def store(self) -> Store:
        if self._store is None:
            self._store = Store(self.home, now=self.now)
        return self._store

    @property
    def resource(self) -> Resource:
        if self._resource is None:
            self._resource = resource(self.home, self.environ)
        return self._resource

    # -- recording -------------------------------------------------------------------------------------

    def count(self, *counters: c.Counter, amounts: Mapping[int, int] | None = None) -> None:
        """Add each counter to today's rows (an amount by position for a sum), when collection is on."""
        if not counters or not self.enabled():
            return
        for index, counter in enumerate(counters):
            self.store.record(counter, self.resource, (amounts or {}).get(index, 1))
            self._milestones(counter)

    def count_once_a_day(self, counter: c.Counter) -> bool:
        if not self.enabled():
            return False
        return self.store.record_once_per_day(counter, self.resource)

    def count_day(self, state_key: str, day: date, rows: list[tuple[c.Counter, int]], window_days: int) -> bool:
        """One finished day's rows, once per day. True once settled (recorded, already reported, or
        out of range) so the reporter drops its copy; False while collection is off."""
        if not self.enabled():
            return False
        today = self.now().date()
        if rows and today - timedelta(days=window_days) <= day <= today:
            self.store.record_day_once(state_key, day, rows, self.resource, window_days)
        return True

    def active(self) -> bool:
        """`hermes.client.active`, at most once in any rolling 24 hours."""
        if not self.enabled():
            return False
        return self.store.record_once_per_interval(ACTIVE_KEY, c.ClientActive(), self.resource)

    def _milestones(self, counter: c.Counter) -> None:
        reach = _MILESTONES.get(type(counter))
        if reach is not None:
            self.milestones(*reach(counter))

    def milestones(self, *reached: c.Milestone) -> None:
        """Latch each install milestone reached, once per install ever, with the install's age."""
        if not reached:
            return
        latched = self.store.latched(MILESTONE_PREFIX)
        reached = tuple(m for m in reached if m not in latched)
        if not reached:
            return
        # No conversation stored yet: this is the first one, starting now (`main` reads it the same way).
        first = first_session_at(self.home) or time.time()
        age = c.install_age_bucket(seconds(max(0.0, time.time() - first)))
        for milestone in reached:
            self.store.record_once_ever(f"{MILESTONE_PREFIX}{milestone}", c.InstallMilestone(age, milestone),
                                        self.resource)

    # -- process facts ---------------------------------------------------------------------------------

    def setup_completed(self, surface: c.SetupSurface, provider: str | None) -> None:
        """A setup flow finished (`hermes setup`, the Desktop's first-run answer)."""
        self.count(c.SetupCompleted(names.provider(provider) if provider else "none", surface))

    def slash_command(self, command: str | c.SlashKind, surface: c.Surface) -> None:
        """A person ran a slash command. *command* is a registry command's canonical name (resolved by
        the caller through `hermes.slash`), or a `SlashKind` for a skill's, a plugin's or an unknown one."""
        self.count(c.SlashCommandUse(str(command), surface))

    def slash_typed(self, line: str, surface: c.Surface, resolve: Callable[[str], Named | None]) -> None:
        """A `/line` the person typed at a terminal or in a chat: its registry command (*resolve* is
        `hermes.slash.registry().resolve`), else `unknown`, so a skill's or plugin's name stays home."""
        word = line.strip().split(None, 1)[0].lstrip("/") if line.strip() else ""
        found = resolve(word) if word else None
        self.slash_command(found.name if found is not None else c.SlashKind.UNKNOWN, surface)

    def startup(self, surface: c.StartupSurface, elapsed: Millis, launch: str = "") -> bool:
        """One measured launch-to-ready time, once per (surface, client launch) in this process; a
        reconnect that reports the same launch again counts nothing (fix 88eb76f02e)."""
        key = (surface, launch[:64])
        with self._lock:
            if elapsed < 0 or key in self._launches or len(self._launches) >= 1024:
                return False
            self._launches.add(key)
        self.count(c.StartupLatency(c.latency_bucket(elapsed), surface))
        return True

    def process_ready(self, surface: c.StartupSurface) -> bool:
        """This process became ready now: count the time since the OS created it (interpreter start
        and imports included), once per process and surface."""
        try:
            created = psutil.Process(os.getpid()).create_time()
        except psutil.Error:
            return False
        return self.startup(surface, millis(max(0.0, time.time() - created) * 1000), f"pid:{os.getpid()}")

    def desktop_update(self, outcome: c.UpdateOutcome, failed_stage: c.UpdateStage, duration: Millis,
                       apply_mode: c.ApplyMode, from_commit: EpochSeconds | None) -> None:
        """One packaged Desktop self-update, reported after the restart that applied it."""
        age = None if from_commit is None else millis(max(0.0, time.time() - from_commit) * 1000)
        failed = outcome is c.UpdateOutcome.FAILED
        self.count(c.UpdateRun(
            apply_mode, c.update_duration_bucket(duration), failed_stage if failed else c.UpdateStage.NONE,
            c.UpdateFailure.UNKNOWN if outcome in (c.UpdateOutcome.FAILED, c.UpdateOutcome.REFUSED)
            else c.UpdateFailure.NONE, c.version_age_bucket(age), c.UpdateKind.DESKTOP, outcome))

    def desktop_friction(self, friction: desktop.DesktopFriction) -> bool:
        """One friction event, at most 50 per (kind, detail) and UTC day in this process."""
        if not self.enabled():
            return False
        key = (self.now().date(), friction.kind, friction.detail)
        with self._lock:
            for stale in [k for k in self._friction if k[0] != key[0]]:
                del self._friction[stale]
            if self._friction.get(key, 0) >= FRICTION_DAILY_CAP:
                return False
            self._friction[key] = self._friction.get(key, 0) + 1
        self.count(friction)
        return True

    def desktop_onboarding(self, step: desktop.OnboardingStep, event: desktop.OnboardingEvent) -> bool:
        """One first-run step transition, once per (step, event) per profile ever (a latch file)."""
        if not self.enabled():
            return False
        latches = self.store.root / ONBOARDING_LATCHES
        latches.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            os.close(os.open(latches / f"{step}.{event}", os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        except FileExistsError:
            return False
        self.count(desktop.DesktopOnboarding(event, step))
        return True

    # -- shipping --------------------------------------------------------------------------------------

    def ship(self, owner: Background) -> Job | None:
        """Package what is due and start a send pass on *owner* when sending is on; the pass's job."""
        policy = self.policy()
        if not policy.enabled:
            if self.store_exists():
                observe(self.store, False)   # a withdrawal closes the window even with nothing to send
            return None
        self.store.package_if_due()
        observe(self.store, policy.send)
        if not policy.send:
            return None
        with self._lock:
            if self._sending is not None and not self._sending.done():
                return self._sending
            try:
                self._sending = owner.thread("shared-metrics-send", self._run, policy.endpoint)
            except Closed:
                return None
            return self._sending

    def store_exists(self) -> bool:
        return (self.home / "telemetry" / "shared_metrics" / "metrics.sqlite3").exists()

    def _run(self, stop: Stop, endpoint: str) -> Pass:
        """One pass. Consent is re-read before each package; the owner closing ends it at the next one."""

        def consented() -> bool:
            now = self.policy()
            return now.send and now.endpoint == endpoint

        return Sender(self.store, endpoint, consented=consented, sleep=lambda pause: stop.wait(seconds(pause)),
                      stopped=lambda: stop.stopped).run()


__all__ = ["Telemetry", "first_session_at"]
