"""Background jobs: every billed ElevenLabs call runs on a worker thread with a record on disk.

A song can take a minute or more. The tool starts the job, waits for it inline as long as the surface allows (a few
seconds in a chat app, several minutes elsewhere) and returns the finished result; when the wait runs out it
returns the job id instead, and `elevenlabs_music_job` reports or waits for the rest.

Records live in `<data folder>/jobs/<id>.json`, written by atomic replace. The running jobs of this process belong to
one `Jobs` (what `setup` returns, `plugin.state`): `close` (the plugin stopping) waits briefly for none and leaves
their records, which a later process reports as lost once older than any request could take; ElevenLabs may still
have billed such a job.
"""

import datetime
import json
import os
import re
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path

from hermes_plugin import JsonValue, Plugin

JOB_ID = re.compile(r"[0-9a-f]{12}")
LOST_AFTER_SECONDS = 1200
KEEP_SECONDS = 7 * 24 * 3600
NO_RETRY = "Retrying right away will not help: tell the user and let them decide when to try again."

type Record = dict[str, JsonValue]


class Failure(Exception):
    """A failure the model should read as the tool's error text."""


def _now() -> str:
    return datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds")


class Jobs:
    """This process's running jobs of one profile's plugin."""

    def __init__(self, plugin: Plugin) -> None:
        self.plugin = plugin
        self.process = uuid.uuid4().hex
        self.live: dict[str, threading.Event] = {}
        self.lock = threading.Lock()
        self.closed = False

    def folder(self) -> Path:
        return self.plugin.data_dir / "jobs"

    def write(self, record: Record) -> None:
        folder = self.folder()
        folder.mkdir(parents=True, exist_ok=True)
        temp = folder / f".{record['id']}.{uuid.uuid4().hex[:6]}.tmp"
        temp.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
        os.replace(temp, folder / f"{record['id']}.json")

    def read(self, job_id: str) -> Record | None:
        if not JOB_ID.fullmatch(job_id):
            return None
        try:
            record = json.loads((self.folder() / f"{job_id}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return record if isinstance(record, dict) and record.get("id") == job_id else None

    def prune(self) -> None:
        """Drop job records older than a week (the songs and their library lines stay)."""
        cutoff = time.time() - KEEP_SECONDS
        for path in self.folder().glob("*.json") if self.folder().is_dir() else ():
            try:
                if path.stat().st_mtime < cutoff:
                    path.unlink()
            except OSError:
                continue

    def start(self, kind: str, label: str, estimate: float, work: Callable[[], Record], session: str) -> str:
        """Record a running job and start *work* on a worker; its id. *work* returns the tool's result, or raises
        `Failure` with the model-readable error."""
        if self.closed:
            raise Failure("Hermes is stopping this plugin; nothing was sent or billed. Start the request again.")
        self.prune()
        job_id = uuid.uuid4().hex[:12]
        record: Record = {"id": job_id, "kind": kind, "label": label[:200], "status": "running", "created_at": _now(),
                          "started": time.time(), "est_seconds": round(estimate), "process": self.process,
                          "session_id": session or None, "result": None, "error": None}
        self.write(record)
        done = threading.Event()
        with self.lock:
            self.live[job_id] = done

        def run() -> None:
            try:
                record.update(status="done", result=work())
            except Failure as exc:
                record.update(status="failed", error=str(exc))
            except Exception as exc:  # the request may have been billed: say so instead of losing the job
                record.update(status="failed", error=(
                    f"unexpected {type(exc).__name__} after the request was sent ({str(exc)[:300]}). ElevenLabs may "
                    f"already have billed it. {NO_RETRY}"))
            record["finished_at"] = _now()
            try:
                self.write(record)
            finally:
                done.set()
                with self.lock:
                    self.live.pop(job_id, None)

        threading.Thread(target=run, name=f"elevenlabs-music-{job_id}", daemon=True).start()
        return job_id

    def wait(self, job_id: str, seconds: float) -> Record | None:
        """The job's record after waiting up to *seconds* for it: a job of this process is waited on directly, one
        from another process (or before a restart) is re-read from disk."""
        with self.lock:
            done = self.live.get(job_id)
        if done is not None:
            done.wait(max(0.0, seconds))
            return self.read(job_id)
        deadline = time.monotonic() + max(0.0, seconds)
        record = self.read(job_id)
        while record is not None and record.get("status") == "running" and not self.lost(record):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            changed = threading.Event()
            changed.wait(min(1.0, remaining))  # another process writes the record: read it again each second
            record = self.read(job_id)
        return record

    def lost(self, record: Record) -> bool:
        if record.get("status") != "running":
            return False
        with self.lock:
            if record.get("id") in self.live:
                return False
        started = record.get("started")
        return isinstance(started, int | float) and time.time() - started > LOST_AFTER_SECONDS

    def close(self) -> None:
        self.closed = True


def elapsed(record: Record) -> float:
    started = record.get("started")
    return max(0.0, time.time() - started) if isinstance(started, int | float) else 0.0


def setup(plugin: Plugin) -> Jobs:
    jobs = Jobs(plugin)
    plugin.on_close(jobs.close)
    return jobs
