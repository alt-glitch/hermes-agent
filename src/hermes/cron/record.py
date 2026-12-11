"""A job as cron reads it: every field of one `jobs.json` entry parsed once, into a frozen `Job` or
an `Unreadable` that says which field and why.

The file is shared with `main`, the desktop and terminal UI, other tools and people editing it by
hand, so `decode` is total: any JSON value in any field gives one of the two, and nothing past this
module reads the stored dict (CRON-4). Three outcomes per entry:

- `Unreadable`: the entry cannot be scheduled (not an object, no usable id, a schedule that does
  not parse, `no_agent` with no script, two monitor sources, a duplicate id). It never runs, and
  `hermes cron list` and `doctor` name the field.
- a `Job` with `problems`: a field of the wrong type that `main`'s normalisers read as unset (a
  number where text belongs, an object where a list belongs) is read as unset here too, so every
  job `main` runs still runs, but each such field is named in `problems` and shown, never ignored
  in silence.
- a clean `Job`.

State is one enum derived from `main`'s three fields (`enabled`, `state`, `paused_at`): a record
with any pause marker is paused, so a half-paused record never fires (CRON-10). The entry as read
rides along as `stored`, an opaque `JsonObject`: it is written back with the scheduler's derived
fields merged in, and its keys are never read.
"""

import enum
import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import tzinfo

from hermes.core import clock, ids
from hermes.core.clock import Instant
from hermes.core.ids import JobId
from hermes.core.json import JsonObject, JsonValue
from hermes.cron.schedule import Every, Once, Schedule, ScheduleError, from_stored


class State(enum.StrEnum):
    SCHEDULED = "scheduled"
    PAUSED = "paused"
    COMPLETED = "completed"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class Origin:
    """The chat a job was created from: where `deliver: origin` sends."""

    platform: str
    chat_id: str
    thread_id: str | None = None


@dataclass(frozen=True, slots=True)
class Repeat:
    times: int | None   # None: forever
    completed: int


@dataclass(frozen=True, slots=True)
class MonitorScript:
    """`monitor_script`: a script under `<home>/scripts/` whose output is watched for change."""

    name: str


@dataclass(frozen=True, slots=True)
class MonitorUrl:
    """`monitor_url`: a page whose content is watched for change."""

    url: str


type Monitor = MonitorScript | MonitorUrl


@dataclass(frozen=True, slots=True)
class Pin:
    """The model a job pins, field by field; an empty field inherits the profile's (as `main`'s
    normaliser reads a blank value as unset)."""

    model: str = ""
    provider: str = ""
    base_url: str = ""
    reasoning: str = ""


@dataclass(frozen=True, slots=True)
class Rung:
    """`unreachable_retry`: the silent re-run of a run that never reached the model."""

    attempt: int
    at: Instant
    cause: str = "model_unreachable"


@dataclass(frozen=True, slots=True)
class Problem:
    """A field read as unset because its value was not usable, and why."""

    field: str
    why: str

    def __str__(self) -> str:
        return f"{self.field}: {self.why}"


@dataclass(frozen=True, slots=True)
class Job:
    id: JobId
    name: str
    schedule: Schedule
    zone: tzinfo
    state: State
    created_at: Instant | None
    next_run_at: Instant | None
    repeat: Repeat
    catch_up: bool | None
    grace_minutes: int | None
    display: str = ""                       # `schedule_display`, else the schedule's own
    prompt: str = ""
    skills: tuple[str, ...] = ()
    script: str | None = None
    interpreter: str | None = None          # the job's own Python for `.py` scripts
    no_agent: bool = False
    monitor: Monitor | None = None
    monitor_hash: str | None = None         # `monitor_state.last_output_hash`: the output last acted on
    context_from: tuple[str, ...] = ()
    deliver: tuple[str, ...] = ()           # the tokens of `deliver`; () means unset
    failure_deliver: tuple[str, ...] = ()
    origin: Origin | None = None
    pin: Pin = Pin()
    toolsets: tuple[str, ...] | None = None  # None: the cron surface's default; () no tools
    workdir: str | None = None
    wrap_response: bool | None = None
    failure_streak: int = 0
    last_delivery_error: str | None = None
    rung: Rung | None = None                # a pending re-run after an unreachable model
    hold_until: Instant | None = None       # `quota_hold_until`: no run before this instant
    manual: str | None = None               # `manual_run_at`: a run-now request not yet taken
    manual_prompt: str | None = None        # `manual_run_prompt`: that request's extra context
    problems: tuple[Problem, ...] = ()
    stored: JsonObject = field(default_factory=dict, repr=False, compare=False)

    @property
    def runnable(self) -> bool:
        return self.state in (State.SCHEDULED, State.ERROR)

    @property
    def phase(self) -> Instant | None:
        """Where an interval's lattice sits: the stored next run, else the creation instant."""
        return self.next_run_at or self.created_at

    @property
    def stored_schedule(self) -> JsonValue:
        """The schedule as stored: a write-back is refused when the file's differs (an edit landed)."""
        return self.stored.get("schedule")

    @property
    def wants_delivery(self) -> bool:
        return self.delivery_tokens() != ("local",)

    def delivery_tokens(self, *, failure: bool = False) -> tuple[str, ...]:
        """`deliver` (or `failure_deliver` for a failure notice); unset is `origin` when the job
        has one, else `local`, as `main` defaults it at create."""
        if failure and self.failure_deliver:
            return self.failure_deliver
        return self.deliver or (("origin",) if self.origin is not None else ("local",))


@dataclass(frozen=True, slots=True)
class Unreadable:
    """A stored entry cron will not run, the field that made it so, and why."""

    index: int
    id: str | None
    field: str
    reason: str

    def __str__(self) -> str:
        return f"{self.field}: {self.reason}"


class _Stop(Exception):
    def __init__(self, name: str, reason: str) -> None:
        super().__init__(reason)
        self.field = name
        self.reason = reason


def _kind(value: object) -> str:
    return {dict: "an object", list: "a list", str: "text", bool: "true/false", int: "a number",
            float: "a number"}.get(type(value), type(value).__name__)


class _Fields:
    """Reads one entry's fields, collecting each it had to ignore."""

    def __init__(self, raw: JsonObject) -> None:
        self.raw = raw
        self.problems: list[Problem] = []

    def ignore(self, name: str, why: str) -> None:
        self.problems.append(Problem(name, why))

    def _wrong(self, name: str, value: object, wanted: str) -> None:
        self.ignore(name, f"is {_kind(value)}, not {wanted}; ignored")

    def text(self, name: str, value: object = None, *, given: bool = False) -> str | None:
        """Stripped text, None for null or blank; another type is ignored with a note."""
        value = value if given else self.raw.get(name)
        if value is None or isinstance(value, str):
            return (value or "").strip() or None
        self._wrong(name, value, "text")
        return None

    def flag(self, name: str) -> bool | None:
        value = self.raw.get(name)
        if value is None or isinstance(value, bool):
            return value
        self._wrong(name, value, "true or false")
        return None

    def count(self, name: str, value: object = None, *, given: bool = False, low: int = 0,
              high: int = 2**31) -> int | None:
        """A whole number in [low, high]; an integral float or digits as text are accepted."""
        value = value if given else self.raw.get(name)
        number: int | None = None
        if type(value) is int:
            number = value
        elif isinstance(value, float) and math.isfinite(value) and value.is_integer():
            number = int(value)
        elif isinstance(value, str) and value.strip().lstrip("-").isdigit() and len(value.strip()) < 12:
            number = int(value.strip())
        elif value is None:
            return None
        if number is None:
            self._wrong(name, value, "a whole number")
            return None
        if not low <= number <= high:
            self.ignore(name, f"{number} is outside {low}..{high}; ignored")
            return None
        return number

    def names(self, name: str) -> tuple[str, ...] | None:
        """A list of names (or one name as text, or a comma list where `main` takes one): ordered,
        unique, blanks dropped. None when unset."""
        value = self.raw.get(name)
        if value is None:
            return None
        items: list[JsonValue] = [value] if isinstance(value, str) else value if isinstance(value, list) else []
        if not isinstance(value, (str, list)):
            self._wrong(name, value, "a list of names")
            return None
        out: list[str] = []
        for item in items:
            if not isinstance(item, (str, int)) or isinstance(item, bool):
                self.ignore(name, f"holds {_kind(item)}, not a name; that item is ignored")
                continue
            text = str(item).strip()
            if text and text not in out:
                out.append(text)
        return tuple(out)

    def obj(self, name: str) -> JsonObject | None:
        value = self.raw.get(name)
        if value is None or isinstance(value, dict):
            return value
        self._wrong(name, value, "an object")
        return None


def state_of(raw: JsonObject) -> State:
    stored = raw.get("state")
    stored = stored.strip() if isinstance(stored, str) else ""
    if stored == State.COMPLETED:
        return State.COMPLETED
    if stored == State.PAUSED or bool(raw.get("paused_at")) or raw.get("enabled", True) is False:
        return State.PAUSED
    return State.ERROR if stored == State.ERROR else State.SCHEDULED


def job_zone(raw: JsonObject, profile_zone: tzinfo) -> tzinfo:
    """The job's pinned zone, else the profile's (an unknown pin is a problem `decode` reports)."""
    pinned = raw.get("timezone")
    if isinstance(pinned, str) and pinned.strip():
        try:
            return clock.named_zone(pinned)
        except clock.UnknownZone:
            return profile_zone
    return profile_zone


def _instant(f: _Fields, name: str, value: JsonValue, zone: tzinfo) -> Instant | None:
    text = f.text(name, value, given=True)
    if text is None:
        return None
    try:
        return clock.parse_instant(text, zone)
    except ValueError:
        f.ignore(name, "is not a date and time; ignored")
        return None


def _origin(f: _Fields) -> Origin | None:
    raw = f.obj("origin")
    if raw is None:
        return None
    platform = f.text("origin.platform", raw.get("platform"), given=True)
    chat = raw.get("chat_id")
    thread = raw.get("thread_id")
    chat_text = str(chat).strip() if isinstance(chat, (str, int)) and not isinstance(chat, bool) else None
    if chat is not None and chat_text is None:
        f._wrong("origin.chat_id", chat, "a chat id")
    thread_text = str(thread).strip() if isinstance(thread, (str, int)) and not isinstance(thread, bool) else None
    if thread is not None and thread_text is None:
        f._wrong("origin.thread_id", thread, "a thread id")
    if not platform or not chat_text or platform == "api_server":   # `main`: an API origin cannot be pushed to
        return None
    return Origin(platform.lower(), chat_text, thread_text or None)


def _deliver(f: _Fields, name: str) -> tuple[str, ...]:
    """`deliver` is comma text or a list of tokens (MCP clients send one)."""
    tokens = f.names(name) or ()
    return tuple(t for token in tokens for t in (p.strip() for p in token.split(",")) if t)


def _repeat(f: _Fields, once: bool) -> Repeat:
    raw = f.obj("repeat") or {}
    times = f.count("repeat.times", raw.get("times"), given=True, low=-(2**31))
    done = f.count("repeat.completed", raw.get("completed"), given=True)
    if times is None and once:
        times = 1
    return Repeat(times if times is not None and times > 0 else None, done or 0)


def _monitor(f: _Fields) -> Monitor | None:
    script = f.text("monitor_script")
    url = f.text("monitor_url")
    if script and url:
        raise _Stop("monitor_script", "monitor_script and monitor_url are both set; a job watches one source")
    return MonitorScript(script) if script else MonitorUrl(url) if url else None


def _rung(f: _Fields, zone: tzinfo) -> Rung | None:
    raw = f.obj("unreachable_retry")
    if raw is None:
        return None
    attempt = f.count("unreachable_retry.attempt", raw.get("attempt"), given=True, low=1, high=10)
    at = _instant(f, "unreachable_retry.at", raw.get("at"), zone)
    cause = f.text("unreachable_retry.cause", raw.get("cause"), given=True)
    return Rung(attempt, at, cause or "model_unreachable") if attempt is not None and at is not None else None


def _monitor_hash(f: _Fields) -> str | None:
    state = f.obj("monitor_state") or {}
    return f.text("monitor_state.last_output_hash", state.get("last_output_hash"), given=True)


def _what_runs(f: _Fields) -> tuple[str | None, bool, Monitor | None]:
    script = f.text("script")
    no_agent = f.flag("no_agent") is True
    monitor = _monitor(f)
    if no_agent and not script:
        raise _Stop("no_agent", "no_agent is set but the job has no script to run")
    if no_agent and monitor is not None:
        raise _Stop("no_agent", "no_agent cannot be combined with a monitor source")
    return script, no_agent, monitor


def _zone(f: _Fields, profile_zone: tzinfo) -> tzinfo:
    pinned = f.text("timezone")
    if pinned is None:
        return profile_zone
    try:
        return clock.named_zone(pinned)
    except clock.UnknownZone:
        f.ignore("timezone", f"{pinned!r} is not a known time zone; the profile's is used")
        return profile_zone


def _decode(raw: JsonObject, profile_zone: tzinfo) -> Job:
    f = _Fields(raw)
    try:
        job_id = ids.job_id(raw.get("id") or raw.get("job_id"))
    except ValueError as error:
        raise _Stop("id", str(error)) from None
    zone = _zone(f, profile_zone)
    try:
        schedule = from_stored(raw.get("schedule"), zone)
    except ScheduleError as error:
        raise _Stop("schedule", str(error)) from None
    script, no_agent, monitor = _what_runs(f)
    # `main`'s run-now stamps `next_run_at` with the request and parks the slot it replaced in
    # `manual_run_restore_at`; the schedule is the parked slot, the request an extra fire (CRON-7).
    manual = f.text("manual_run_at")
    next_run = raw.get("next_run_at")
    if manual is not None and isinstance(next_run, str) and next_run.strip() == manual:
        next_run = raw.get("manual_run_restore_at")
    skills = f.names("skills")
    if skills is None:   # `skill` is `main`'s legacy one-skill mirror
        skills = f.names("skill")
    pin = Pin(f.text("model") or "", f.text("provider") or "", (f.text("base_url") or "").rstrip("/"),
              f.text("reasoning_effort") or "")
    state = state_of(raw)
    for name, value in (("paused_at", raw.get("paused_at")), ("state", raw.get("state"))):
        f.text(name, value, given=True)
    f.flag("enabled")
    return Job(
        id=job_id, name=f.text("name") or job_id, schedule=schedule, zone=zone, state=state,
        created_at=_instant(f, "created_at", raw.get("created_at"), zone),
        next_run_at=_instant(f, "next_run_at", next_run, zone), repeat=_repeat(f, isinstance(schedule, Once)),
        catch_up=f.flag("catch_up"), grace_minutes=f.count("grace_minutes", high=1440),
        display=f.text("schedule_display") or schedule.display, prompt=f.text("prompt") or "",
        skills=skills or (), script=script, interpreter=f.text("interpreter"), no_agent=no_agent, monitor=monitor,
        monitor_hash=_monitor_hash(f),
        context_from=f.names("context_from") or (), deliver=_deliver(f, "deliver"),
        failure_deliver=_deliver(f, "failure_deliver"), origin=_origin(f), pin=pin,
        toolsets=f.names("enabled_toolsets"), workdir=f.text("workdir"), wrap_response=f.flag("wrap_response"),
        failure_streak=f.count("failure_streak") or 0, last_delivery_error=f.text("last_delivery_error"),
        rung=_rung(f, zone), hold_until=_instant(f, "quota_hold_until", raw.get("quota_hold_until"), zone),
        manual=manual, manual_prompt=f.text("manual_run_prompt"),
        problems=tuple(f.problems), stored=raw)


def decode(index: int, raw: object, profile_zone: tzinfo) -> Job | Unreadable:
    if not isinstance(raw, dict):
        return Unreadable(index, None, "*", f"the entry is {_kind(raw)}, not an object")
    entry: JsonObject = raw
    named = entry.get("id")
    try:
        return _decode(entry, profile_zone)
    except _Stop as stop:
        return Unreadable(index, named if isinstance(named, str) else None, stop.field, stop.reason)


@dataclass(frozen=True, slots=True)
class Loaded:
    jobs: Mapping[JobId, Job]
    unreadable: tuple[Unreadable, ...]


def decode_all(entries: Iterable[object], profile_zone: tzinfo) -> Loaded:
    """A second entry with an id already seen is unreadable, so a duplicate never runs twice (CRON-5)."""
    jobs: dict[JobId, Job] = {}
    bad: list[Unreadable] = []
    for index, raw in enumerate(entries):
        got = decode(index, raw, profile_zone)
        if isinstance(got, Unreadable):
            bad.append(got)
        elif got.id in jobs:
            bad.append(Unreadable(index, got.id, "id", "duplicate id: an earlier entry has it and is the one run"))
        else:
            jobs[got.id] = got
    return Loaded(jobs, tuple(bad))


def is_interval(job: Job) -> bool:
    return isinstance(job.schedule, Every)
