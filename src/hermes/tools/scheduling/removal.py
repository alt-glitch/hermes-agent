"""Recoverable routine deletion.

Move the entire record from the scheduler's list to a short-lived holding
area in the same atomic jobs.json write. The retained outputs and notepad
stay put until the operator dismisses the banner or its deadline passes.
A token identifies a single gesture; a stale tab cannot remove a later job.
"""
import hashlib
import json
import math
import shutil
from typing import Literal

from hermes.core import ids
from hermes.core.json import JsonMapping, JsonObject
from hermes.tools.scheduling.jobs import Jobs, Store, StoreError
from hermes.tools.scheduling.tool import executions

_KEY = "pending_removals"
_WINDOW = 10


def revision(record: JsonMapping) -> str:
    return hashlib.sha256(json.dumps(record, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _held(jobs: Jobs) -> JsonObject:
    pending = jobs.top.get(_KEY, {})
    if not isinstance(pending, dict):
        raise StoreError("Invalid pending removals in cron/jobs.json. No job has been changed.")
    return pending


def cleanup(store: Store, key: ids.JobId) -> None:
    """Clear the deleted routine's side files while its ID remains reserved by the writer."""
    output = store.output_dir(key)
    if not any(path.is_symlink() for path in (output, output.parent, output.parent.parent)):
        shutil.rmtree(output, ignore_errors=True)
    executions.clear_notepad(store.cron_dir, key)


def _discard(store: Store, jobs: Jobs, key: ids.JobId, *, remove_files: bool) -> None:
    if remove_files and jobs.find(key) is None:
        jobs.after_write.append(lambda: cleanup(store, key))
    pending = _held(jobs)
    pending.pop(key)
    if not pending:
        jobs.top.pop(_KEY)
    jobs.changed = True


def _deadline(entry: JsonObject) -> float:
    when = entry.get("until")
    if not isinstance(when, (int, float)) or not math.isfinite(when):
        raise StoreError("This deletion has no valid deadline.")
    return when


def change(store: Store, key: ids.JobId, action: Literal["hold", "undo", "commit"],
           expected: str, token: str) -> tuple[Literal["held", "restored", "removed"], int]:
    if not token or len(token) > 128:
        raise ValueError("Invalid removal token.")
    with store.editing() as jobs:
        pending = _held(jobs)
        entry = pending.get(key)
        current = jobs.find(key)
        now = store.now().timestamp()
        if entry is None:
            if action == "commit" and current is None:
                return "removed", 0
            if action == "undo" and current and revision(current) == expected:
                return "restored", 0
            if action != "hold" or current is None:
                raise ValueError("This deletion is no longer pending.")
            if revision(current) != expected or sum(row.get("id") == key for row in jobs.records()) != 1:
                raise ValueError("This routine changed. Review it again before deleting.")
            if executions.live_execution(store.cron_dir, key):
                raise ValueError("Stop the running attempt before deleting this routine.")
            created: JsonObject = {"token": token, "record": current, "until": now + _WINDOW,
                                   "index": jobs.entries.index(current)}
            entry = created
            pending[key] = entry
            jobs.top[_KEY] = pending
            jobs.drop(key)
        if not isinstance(entry, dict) or entry.get("token") != token:
            raise ValueError("Another window is deleting this routine.")
        held = entry.get("record")
        if not isinstance(held, dict) or held.get("id") != key or revision(held) != expected:
            raise ValueError("This routine has changed since the deletion request.")
        remaining = _deadline(entry) - now
        if action == "hold" and remaining > 0:
            return "held", math.ceil(remaining * 1000)
        if action == "undo" and remaining > 0:
            if jobs.find(key) is not None:
                raise ValueError("A new job has this ID. Undo cannot overwrite it.")
            index = entry.get("index")
            jobs.entries.insert(index if isinstance(index, int) and index >= 0 else len(jobs.entries), held)
            _discard(store, jobs, key, remove_files=False)
            return "restored", 0
        _discard(store, jobs, key, remove_files=True)
        return "removed", 0


def expire(store: Store, now: float) -> None:
    """A scheduler tick also closes expired holds after a lost client or a restart."""
    if not store.read().top.get(_KEY):
        return
    with store.editing() as jobs:
        for name, entry in list(_held(jobs).items()):
            if not isinstance(entry, dict):
                continue
            try:
                key = ids.job_id(name)
                deadline = _deadline(entry)
            except (ids.InvalidId, StoreError):
                continue
            record = entry.get("record")
            if deadline <= now and isinstance(record, dict) and record.get("id") == key:
                _discard(store, jobs, key, remove_files=True)
