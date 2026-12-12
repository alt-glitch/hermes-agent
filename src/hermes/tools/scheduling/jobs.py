"""The jobs file, `<home>/cron/jobs.json`: `{"jobs": [...], "updated_at": ...}`, as `main` writes it.

The scheduler, `hermes cron` and hand edits share the file, so:

- every change holds `<home>/cron/.jobs.lock` (the `flock` `main` takes) across read and replace;
- a change rewrites only the record it means to; every other entry, and every key this build does
  not know (scheduler bookkeeping), is written back as it was read (TS04);
- a file that cannot be read is an error, never an empty list (TS04);
- reading a record is total: any JSON value yields a view, so one malformed record never hides
  or blocks the others (CRON-4).

The cron package (scheduler: tick, run, deliver) can take this module as its job store.
"""
import hashlib
import json
import os
from collections.abc import Callable, Generator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from hermes.core import fs
from hermes.core.home import Home
from hermes.core.ids import JobId
from hermes.core.json import JsonMapping, JsonObject, JsonValue

LOCK_TIMEOUT = 30.0
TERMINAL = frozenset({"completed", "error"})


class StoreError(Exception):
    """The jobs file cannot be used; the message is the model's."""


class ChangedJob(Exception):
    """An operator requested an edit on a snapshot that is no longer current."""


def revision(record: JsonMapping) -> str:
    return hashlib.sha256(json.dumps(record, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class AmbiguousReference(LookupError):
    def __init__(self, ref: str, matches: list[JsonObject]) -> None:
        self.matches = matches
        ids = ", ".join(str(m["id"]) for m in matches)
        super().__init__(f"Job name '{ref}' is ambiguous — matches {len(matches)} jobs: {ids}. "
                         "Use the job ID instead.")


@dataclass
class Jobs:
    """The file's entries as read; dict entries are job records."""

    entries: list[JsonValue]
    top: JsonObject = field(default_factory=dict)
    changed: bool = False
    # Side effects of an edit run only after publication, before another writer can reuse a job ID.
    after_write: list[Callable[[], None]] = field(default_factory=list, repr=False, compare=False)

    def records(self) -> list[JsonObject]:
        return [e for e in self.entries if isinstance(e, dict)]

    def find(self, job_id: object, *, expected: str | None = None) -> JsonObject | None:
        if not isinstance(job_id, str):
            return None
        matches = (r for r in self.records() if r.get("id") == job_id)
        record = next(matches, None)
        if expected is not None and (record is None or revision(record) != expected or next(matches, None) is not None):
            raise ChangedJob("This scheduled job changed. Reopen it to review the latest version.")
        return record

    def resolve(self, ref: str) -> JsonObject | None:
        """The record an id or (case-insensitive, unique) name names."""
        if not ref:
            return None
        if (record := self.find(ref)) is not None:
            return record
        named = [r for r in self.records()
                 if isinstance(r.get("name"), str) and text(r.get("name")).lower() == ref.lower()]
        if len(named) > 1:
            raise AmbiguousReference(ref, [view(r) for r in named])
        return named[0] if named else None

    def add(self, record: JsonObject) -> None:
        self.entries.append(record)
        self.changed = True

    def put(self, record: JsonObject) -> None:
        """Replace the record with the same id in place."""
        self.entries = [record if isinstance(e, dict) and e.get("id") == record["id"] else e for e in self.entries]
        self.changed = True

    def drop(self, job_id: JobId) -> None:
        self.entries = [e for e in self.entries if not (isinstance(e, dict) and e.get("id") == job_id)]
        self.changed = True


@dataclass(frozen=True, slots=True)
class Store:
    home: Home
    now: Callable[[], datetime]

    @property
    def cron_dir(self) -> Path:
        return self.home.path / "cron"

    @property
    def path(self) -> Path:
        return self.cron_dir / "jobs.json"

    def output_dir(self, job_id: JobId) -> Path:
        return self.cron_dir / "output" / job_id

    def _dirs(self) -> None:
        """`main` makes `cron/` and `cron/output/` owner-only on every load."""
        for directory in (self.home.mkdir("cron"), self.home.mkdir("cron", "output")):
            with suppress(OSError):
                os.chmod(directory, 0o700)

    def read(self) -> Jobs:
        self._dirs()
        try:
            raw = self.path.read_bytes()
        except FileNotFoundError:
            return Jobs([])
        except OSError as error:
            raise StoreError(f"Failed to read cron database: {error}") from None
        try:
            text = raw.decode("utf-8-sig")
            try:
                data = json.loads(text)
            except json.JSONDecodeError:  # raw control characters inside strings (hand edits)
                data = json.loads(text, strict=False)
        except ValueError as error:
            raise StoreError(f"Cron database corrupted and unrepairable: {error}") from None
        return _shape(data)

    def encode(self, jobs: Jobs) -> bytes:
        payload = {**jobs.top, "jobs": jobs.entries, "updated_at": self.now().isoformat()}
        return json.dumps(payload, indent=2, ensure_ascii=False).encode()

    @contextmanager
    def editing(self) -> Generator[Jobs]:
        """Lock, read, hand over the jobs, and write them back if they changed."""
        self._dirs()
        try:
            lock = fs.FileLock(self.cron_dir / ".jobs.lock", timeout=LOCK_TIMEOUT)
            lock.acquire()
        except fs.LockTimeout:
            raise StoreError(f"Timed out after {LOCK_TIMEOUT:.0f}s waiting for the cron jobs lock "
                             f"({self.cron_dir / '.jobs.lock'}): another process holds it. Nothing was changed; "
                             "try again.") from None
        try:
            jobs = self.read()
            yield jobs
            if jobs.changed:
                fs.atomic_write(self.path, self.encode(jobs), mode=0o600)
                for action in jobs.after_write:
                    action()
        finally:
            lock.release()


def _shape(data: JsonValue) -> Jobs:
    if isinstance(data, list):
        return Jobs(list(data))
    if not isinstance(data, dict):
        raise StoreError(f"Cron database corrupted: expected {{'jobs': [...]}}, got {type(data).__name__}")
    entries = data.get("jobs", [])
    top = {k: v for k, v in data.items() if k not in ("jobs", "updated_at")}
    if isinstance(entries, dict):  # an id-keyed map from an external tool
        keyed: list[JsonValue] = [{**v, "id": v.get("id") or k} for k, v in entries.items() if isinstance(v, dict)]
        entries = keyed
    if not isinstance(entries, list):
        # `main` replaced this with an empty list and saved it, dropping every job.
        raise StoreError(f"Cron database corrupted: its 'jobs' field is a {type(entries).__name__}, not a list. "
                         "Nothing was changed; fix the file by hand.")
    return Jobs(entries, top)


# --- reading one record ------------------------------------------------------------------------


def text(value: object) -> str:
    return "" if value is None else str(value)


def skills(skill: object, many: object) -> list[str]:
    """The ordered, unique skill names of a `skill`/`skills` pair; anything else reads as none."""
    items = [skill] if many is None and skill else [many] if isinstance(many, str) else many
    if not isinstance(items, list):
        return []
    out: list[str] = []
    for item in items:
        name = text(item if item is not None else "").strip()
        if name and name not in out:
            out.append(name)
    return out


def repeat(record: JsonMapping) -> JsonObject:
    value = record.get("repeat")
    return value if isinstance(value, dict) else {}


def paused_marker(record: JsonMapping) -> bool:
    return text(record.get("state")).strip() == "paused" or bool(record.get("paused_at"))


def runnable(record: JsonMapping) -> bool:
    """The scheduler may fire it: enabled and no pause marker (a half-paused record never fires)."""
    return bool(record.get("enabled", True)) and not paused_marker(record)


def schedule_kind(record: JsonMapping) -> JsonValue:
    schedule = record.get("schedule")
    return schedule.get("kind") if isinstance(schedule, dict) else None


def terminal(record: JsonMapping) -> bool:
    return record.get("state") in TERMINAL


def recoverable_error(record: JsonMapping) -> bool:
    """A recurring job left in `error` (its next run could not be computed) is not finished."""
    return record.get("state") == "error" and schedule_kind(record) in ("cron", "interval")


def effective_state(record: JsonMapping) -> str:
    """The state shown: derived from `enabled`, so an enabled job never reads as paused."""
    stored = text(record.get("state")).strip()
    if stored in TERMINAL:
        return stored
    if not record.get("enabled", True):
        return "paused" if paused_marker(record) else stored or "paused"
    return "scheduled" if stored == "paused" or record.get("paused_at") else stored or "scheduled"


def _display(record: JsonMapping) -> str:
    if shown := text(record.get("schedule_display")).strip():
        return shown
    schedule = record.get("schedule")
    if isinstance(schedule, dict):
        return next((t for k in ("display", "value", "expr", "run_at") if (t := text(schedule.get(k)).strip())), "?")
    return "?" if schedule is None else str(schedule)


def view(record: JsonMapping) -> JsonObject:
    """The record as readers see it: skill fields aligned, text fields filled, state derived."""
    out: JsonObject = dict(record)
    names = skills(record.get("skill"), record.get("skills"))
    out["skills"] = list[JsonValue](names)
    out["skill"] = names[0] if names else None
    out["id"] = job_id = text(record.get("id")) or "unknown"
    out["prompt"] = prompt = text(record.get("prompt"))
    if not (name := text(record.get("name")).strip()):
        label = prompt or (names[0] if names else "") or text(record.get("script")).strip() or job_id
        name = label[:50].strip() or "cron job"
    out["name"] = name
    out["schedule_display"] = _display(out)
    out["state"] = effective_state(out)
    return out
