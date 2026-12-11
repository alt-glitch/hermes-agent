"""Background processes of one conversation: started on its backend, read by one monitor thread,
ended exactly once (`Completion`), and announced to the agent as `Notice`s.

- Output is kept as a rolling tail of `KEEP_CHARS` characters. The tail is cut at a line boundary,
  so a single-line secret is never kept as a fragment; every view of it is redacted whole and cut
  after (TS11).
- Whoever sees the end first (the monitor at end-of-output, a poll, a wait, a kill, the close of the
  conversation, a backend that stopped answering) publishes it through `Completion.set_once`; the
  receipt, the checkpoint and the notice hang off that one publication (TS14).
- Files kept in `main`'s formats because others read them: `processes.json` (running processes, read
  by `hermes update --force` and catalog plugins) and `logs/process-results/proc_*.json` (results
  retrievable by session_id for 7 days, newest 64).
"""

import codecs
import collections
import contextlib
import os
import select
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from hermes.core import fs, units
from hermes.core.background import (
    TAIL_CHARS,
    Finished,
    Lost,
    NotSent,
    Output,
    OutputChunk,
    Process,
    ProcId,
    Running,
    Sent,
    Signalled,
    StartedBy,
    Stdin,
    StopSource,
    Watch,
    completion_reason,
    ended,
    exit_code,
    new_proc_id,
    proc_id,
    termination_source,
)
from hermes.core.owner import Background, Stop
from hermes.core.owner import Job as Owned
from hermes.core.proc import ProcessId
from hermes.core.units import EpochSeconds, Seconds, epoch_seconds
from hermes.tools.exec.backends.contract import Backend, BackendError, Job
from hermes.tools.exec.completion import Completion, Notice

KEEP_CHARS = 200_000
COMPLETION_CHARS = TAIL_CHARS
RESULT_KEEP_S = 7 * 24 * 3600
RESULT_KEEP_N = 64
_LINGER_S = 0.3
_WATCH_SPACING_S = 15.0
_WATCH_STRIKES = 3
_WATCH_LIFETIME = 8
_HEARTBEAT_MIN = 60
_IDLE = units.seconds(0.25)


@dataclass(frozen=True, slots=True)
class Launch:
    """What the model asked for when it started the process."""

    command: str
    cwd: str
    notify: bool = False
    watch: tuple[str, ...] = ()
    heartbeat: int = 0
    persist: bool = False
    pty: bool = False
    turn: int = 0                      # the user turn of the conversation that started it


class Tail:
    """The newest `KEEP_CHARS` characters of a stream, cut at a line boundary."""

    __slots__ = ("_decoder", "text", "total")

    def __init__(self) -> None:
        self._decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self.text, self.total = "", 0

    def feed(self, chunk: bytes, final: bool = False) -> str:
        piece = self._decoder.decode(chunk, final)
        self.total += len(piece)
        text = self.text + piece
        if len(text) > KEEP_CHARS:
            cut = len(text) - KEEP_CHARS
            newline = text.find("\n", cut)
            text = text[newline + 1:] if newline != -1 and newline - cut < 4096 else text[cut:]
        self.text = text
        return piece


class Proc:
    """One background process and everything observed about it."""

    def __init__(self, pid_: ProcId, launch: Launch, job: Job, owner: str, backend: str) -> None:
        self.id, self.launch, self.job, self.owner, self.backend = pid_, launch, job, owner, backend
        self.turn = launch.turn
        self.started = time.time()
        self.completion = Completion()
        self.tail = Tail()
        self.lock = threading.RLock()           # one reader of the job at a time
        self.eof, self.exited_seen, self.killing = False, 0.0, False
        self.consumed = False                   # a wait, log, kill or acknowledged poll took the result
        self.notify = launch.notify
        self.quiet_checks, self.last_total = 0, 0
        self.watch_hits, self.watch_last, self.watch_strikes, self.watch_suppressed = 0, 0.0, 0, 0
        self.watch_off = not launch.watch
        self.watch_why = ""                     # why watching stopped, once it has
        self.beat_seq, self.beat_next, self.beat_total = 0, self.started + max(launch.heartbeat, _HEARTBEAT_MIN), 0
        self.last_read = 0.0
        self.host_id = ProcessId.read(job.pid) if job.pid and backend == "local" else None

    @property
    def running(self) -> bool:
        return self.completion.get() is None


@dataclass(slots=True)
class _Flags:
    closed: bool = False


class Processes:
    """The background processes of one conversation. `redact_as(text, command)` masks what a command
    printed (ANSI stripped first); `redact_command` masks a command line."""

    def __init__(self, *, home: Path, owner: str, redact_as: Callable[[str, str], str],
                 redact_command: Callable[[str], str], grace: float,
                 observe: Callable[[Process], None] | None = None,
                 printed: Callable[[ProcId], None] | None = None) -> None:
        self.home, self.owner, self.redact_as, self.grace = home, owner, redact_as, grace
        self.redact_command = redact_command
        self.observe = observe              # told the value at start, at the end, at each watch match
        self.printed = printed              # told a process printed more (a follower then asks `follow`)
        self._procs: dict[str, Proc] = {}
        self._lock = threading.Lock()
        self._inbox: collections.deque[Notice] = collections.deque()
        self._arrived = threading.Condition()
        self._jobs = Background(f"processes:{owner[:8]}")
        self._monitor: Owned | None = None
        self._flags = _Flags()

    # --- starting and finding -------------------------------------------------------------

    def start(self, backend: Backend, script: str, launch: Launch) -> Proc:
        """Start *script* in the background. Raises `OSError` or `BackendError` when it cannot."""
        job = backend.start(script, cwd=launch.cwd, pty=launch.pty)
        proc = Proc(new_proc_id(), launch, job, self.owner, backend.name)
        proc.completion.subscribe(lambda outcome: self._finished(proc, outcome))
        with self._lock:
            self._procs[proc.id] = proc
            if self._monitor is None or self._monitor.done():
                self._monitor = self._jobs.thread("monitor", self._watch)
        self._checkpoint()
        self._tell(proc)
        return proc

    def value(self, proc: Proc) -> Process:
        """The process as every surface shows it: state, output by reference with a redacted tail."""
        with proc.lock:
            held, seen = proc.tail.text, proc.tail.total
        finished = proc.completion.get()
        shown = self.redact_as(held, proc.launch.command)
        tail, cut = tail_of(shown, TAIL_CHARS)
        receipt = str(self.home / "logs" / "process-results" / f"{proc.id}.json") if finished is not None else None
        launch = proc.launch
        watch = Watch(patterns=launch.watch, hits=proc.watch_hits,
                      off=proc.watch_why if launch.watch and proc.watch_off else None)
        return Process(id=proc.id, command=self.redact_command(launch.command), cwd=launch.cwd, backend=proc.backend,
                       pty=launch.pty, started_by=StartedBy(session=proc.owner, turn=proc.turn),
                       started_at=epoch_seconds(proc.started), notify=proc.notify, heartbeat_s=launch.heartbeat,
                       persist=launch.persist, state=finished or Running(since=epoch_seconds(proc.started)),
                       output=Output(seen=seen, kept=len(held), tail=tail, tail_cut=cut, truncated=seen > len(held),
                                     receipt=receipt), watch=watch)

    def _tell(self, proc: Proc) -> None:
        if self.observe is not None:
            self.observe(self.value(proc))

    def all(self) -> list[Proc]:
        with self._lock:
            return list(self._procs.values())

    def find(self, ref: str) -> Proc | None:
        """By exact id, else by a unique prefix (a bare hex prefix gets `proc_`; at least 4
        characters after it)."""
        with self._lock:
            if ref in self._procs:
                return self._procs[ref]
            want = ref if ref.startswith("proc_") else f"proc_{ref}"
            if len(want) < len("proc_") + 4:
                return None
            hits = [p for key, p in self._procs.items() if key.startswith(want)]
        return hits[0] if len(hits) == 1 else None

    def receipt(self, ref: str) -> dict[str, Any] | None:
        """A finished process's saved result, from this conversation only."""
        want = ref if ref.startswith("proc_") else f"proc_{ref}"
        if len(want) < len("proc_") + 4:
            return None
        found = []
        for path in _results(self.home):
            if path.stem == want or path.stem.startswith(want):
                data = fs.read_json(path)
                if isinstance(data, dict) and self.owner in (data.get("owner_task_id"), data.get("session_key")):
                    found.append(data)
        exact = [d for d in found if d.get("id") == want]
        return exact[0] if exact else found[0] if len(found) == 1 else None

    # --- observing ------------------------------------------------------------------------

    def settle(self, proc: Proc) -> Finished | None:
        """Read what the process printed and publish its end if it has ended."""
        with proc.lock:
            if not proc.running:
                return proc.completion.get()
            try:
                self._read(proc)
            except (BackendError, OSError):
                self._publish(proc, Lost(cause="backend_gone", at=_now()))
                return proc.completion.get()
            code = proc.job.poll()
            if code is None or proc.killing:
                return None
            now = time.monotonic()
            proc.exited_seen = proc.exited_seen or now
            if proc.eof or now - proc.exited_seen > _LINGER_S:
                self._publish(proc, ended(code, _now()))
        return proc.completion.get()

    def _read(self, proc: Proc) -> None:
        if proc.eof:
            return
        proc.last_read = time.monotonic()
        while True:
            chunk = proc.job.read()
            if chunk is None:
                proc.eof = True
                proc.tail.feed(b"", final=True)
                return
            if not chunk:
                return
            self._watch_lines(proc, proc.tail.feed(chunk))
            if self.printed is not None:
                self.printed(proc.id)

    def follow(self, proc: Proc, after: int) -> OutputChunk:
        """What *proc* printed after offset *after* (characters printed, `Output.seen`), redacted; reads it first.
        What was dropped before anyone asked is a `gap`, never invented."""
        finished = self.settle(proc)
        with proc.lock:
            held, seen = proc.tail.text, proc.tail.total
        start = max(after, seen - len(held), 0)
        text = self.redact_as(held[len(held) - (seen - start):] if seen > start else "", proc.launch.command)
        return OutputChunk(process=proc.id, offset=start, next=seen, text=text, gap=start > after,
                           done=finished is not None)

    def send(self, proc: Proc, text: str, *, eof: bool = False) -> Stdin:
        """*text* to *proc*'s stdin, then its end of file when *eof* (`process_manage write/submit/close`, a
        surface's `processes.send`). Refused, never raised: finished, no stdin, not local, or the write failed."""
        if self.settle(proc) is not None:
            return NotSent(process=proc.id, reason="finished")
        if proc.job.stdin is None:
            return NotSent(process=proc.id, reason="no_stdin" if proc.backend == "local" else "remote")
        data = text.encode("utf-8", "surrogateescape")
        try:
            if data:
                proc.job.write(data)
            if eof:
                proc.job.close_stdin()
        except OSError as error:
            return NotSent(process=proc.id, reason="error", detail=str(error))
        return Sent(process=proc.id, written=len(text), closed=eof)

    def _publish(self, proc: Proc, state: Finished) -> None:
        proc.completion.set_once(state)

    def wait(self, proc: Proc, timeout: Seconds, stop: Callable[[], bool]) -> Finished | None:
        until = time.monotonic() + timeout
        while (outcome := self.settle(proc)) is None:
            if stop() or time.monotonic() >= until:
                return None
            proc.completion.wait(units.seconds(min(0.1, max(0.0, until - time.monotonic()))))
        return outcome

    def kill(self, proc: Proc, stopped_by: StopSource = "model") -> list[int] | None:
        """End a running process. None when proven gone (or already ended); else the survivors."""
        if self.settle(proc) is not None:
            return None
        with proc.lock:
            proc.killing = True
        try:
            proven = proc.job.kill(self.grace)
        except (BackendError, OSError):
            proven = False
        with proc.lock:
            proc.killing = False
            if not proven:
                return [m.pid for m in _survivors(proc)] or ([proc.job.pid] if proc.job.pid else [])
            with contextlib.suppress(BackendError, OSError):
                self._read(proc)
            self._publish(proc, Signalled(signal=15, code=-15, stopped_by=stopped_by, at=_now()))
        return None

    def close(self) -> None:
        """The conversation ended: kill what it started, except processes asked to persist."""
        self._flags.closed = True
        for proc in self.all():
            if proc.running and not proc.launch.persist:
                self.kill(proc, "session_close")

    # --- notices --------------------------------------------------------------------------

    def drain(self) -> list[Notice]:
        with self._arrived:
            notices = [n for n in self._inbox if not self._spent(n)]
            self._inbox.clear()
        return notices

    def next(self, timeout: Seconds | None) -> Notice | None:
        until = None if timeout is None else time.monotonic() + timeout
        with self._arrived:
            while True:
                while self._inbox:
                    notice = self._inbox.popleft()
                    if not self._spent(notice):
                        return notice
                left = None if until is None else until - time.monotonic()
                if left is not None and left <= 0:
                    return None
                self._arrived.wait(left)

    def expecting(self) -> bool:
        return any(p.running and (p.notify or not p.watch_off or p.launch.heartbeat) for p in self.all())

    def _spent(self, notice: Notice) -> bool:
        proc = self._procs.get(notice.session_id)
        return notice.kind == "completion" and proc is not None and proc.consumed

    def _post(self, notice: Notice) -> None:
        with self._arrived:
            self._inbox.append(notice)
            self._arrived.notify_all()

    # --- the monitor ----------------------------------------------------------------------

    def _watch(self, stop: Stop) -> None:
        """Until nothing runs: read each process as it prints, settle each end, beat each heartbeat. Not stopped
        when the conversation closes: a process asked to persist still reaches its one end and receipt."""
        while (running := [p for p in self.all() if p.running]) and not stop.stopped:
            fds = {fd: p for p in running if (fd := p.job.fileno()) is not None and not p.eof}
            try:
                ready = select.select(list(fds), [], [], 0.25)[0] if fds else []
            except (OSError, ValueError):
                ready = []
            if not fds:
                stop.wait(_IDLE)
            now = time.monotonic()
            for proc in running:
                due = proc.job.fileno() is None and now - proc.last_read >= proc.job.interval
                if due or proc.job.fileno() in ready or proc.eof or proc.job.poll() is not None:
                    self.settle(proc)
                self._beat(proc)

    def _finished(self, proc: Proc, state: Finished) -> None:
        proc.job.release()
        self._save_receipt(proc, state)
        self._checkpoint()
        value = self.value(proc)
        if proc.notify:
            notice = completion_notice(proc, state, self.redact_as(proc.tail.text, proc.launch.command),
                                       value.command)
            self._post(Notice(notice.kind, notice.session_id, notice.text, notice.title, notice.payload, value))
        if self.observe is not None:
            self.observe(value)

    # --- watch patterns and heartbeats ----------------------------------------------------

    def _watch_lines(self, proc: Proc, piece: str) -> None:
        if proc.watch_off or not piece:
            return
        lines = [ln for ln in piece.splitlines() if any(p in ln for p in proc.launch.watch)]
        if not lines:
            return
        now = time.monotonic()
        if now - proc.watch_last < _WATCH_SPACING_S:
            proc.watch_suppressed += 1
            if proc.watch_suppressed == 1:
                proc.watch_strikes += 1
            if proc.watch_strikes >= _WATCH_STRIKES:
                self._watch_disable(proc, f"{_WATCH_STRIKES} consecutive rate-limit windows triggered "
                                          f"(min spacing {int(_WATCH_SPACING_S)}s). ")
            return
        pattern = next(p for p in proc.launch.watch if any(p in ln for ln in lines))
        command = self.redact_command(proc.launch.command)
        output = self.redact_as("\n".join(lines[:20]), proc.launch.command)
        output = output[:2000] + "\n...(truncated)" if len(output) > 2000 else output
        suppressed, proc.watch_suppressed = proc.watch_suppressed, 0
        if not suppressed:
            proc.watch_strikes = 0
        proc.watch_last, proc.watch_hits = now, proc.watch_hits + 1
        text = (f"Background process {proc.id} matched watch pattern \"{pattern}\".\n"
                f"Command: {command}\nMatched output:\n{output}"
                + (f"\n({suppressed} earlier matches were suppressed by rate limit)" if suppressed else ""))
        self._post(Notice("watch_match", proc.id, text, f"Background Process Output: {short(command)}",
                          {"type": "watch_match", "session_id": proc.id, "pattern": pattern, "output": output,
                           "suppressed": suppressed}))
        if proc.watch_hits >= _WATCH_LIFETIME:
            self._watch_disable(proc, f"reached the lifetime cap of {_WATCH_LIFETIME} delivered matches. ")

    def _watch_disable(self, proc: Proc, why: str) -> None:
        proc.watch_off, proc.notify, proc.watch_why = True, True, why.strip()
        message = (f"Watch patterns disabled for process {proc.id} — {why}Falling back to notify_on_complete "
                   "semantics; you'll get exactly one notification when the process exits.")
        self._post(Notice("watch_disabled", proc.id, message, message,
                          {"type": "watch_disabled", "session_id": proc.id, "message": message}))

    def _beat(self, proc: Proc) -> None:
        interval = proc.launch.heartbeat and max(proc.launch.heartbeat, _HEARTBEAT_MIN)
        if not interval or not proc.running or time.time() < proc.beat_next:
            return
        proc.beat_next = time.time() + interval
        with proc.lock:
            fresh, total, text = proc.tail.total - proc.beat_total, proc.tail.total, proc.tail.text
        if not fresh:
            return
        # From the start of the line the new output begins in, so no secret is cut before it is masked.
        begin = text.rfind("\n", 0, max(0, len(text) - fresh)) + 1
        seen = self.redact_as(text[begin:], proc.launch.command)
        proc.beat_total, proc.beat_seq = total, proc.beat_seq + 1
        shown, omitted = seen[-2000:], max(0, len(seen) - 2000)
        elapsed, command = time.time() - proc.started, self.redact_command(proc.launch.command)
        body = (f"Background process {proc.id} heartbeat #{proc.beat_seq} — still running after {age(elapsed)} "
                f"(next in {interval}s when there is new output; you will also be told when it exits).\n"
                f"Command: {command}\nOutput since last heartbeat:\n"
                + (f"...({omitted} earlier characters omitted)\n" if omitted else "") + shown)
        self._post(Notice("heartbeat", proc.id, body, f"Background Process Output after {age(elapsed)}: "
                          f"{short(command)}", {"type": "heartbeat", "session_id": proc.id, "seq": proc.beat_seq,
                                                "interval": interval, "elapsed": elapsed, "output": shown,
                                                "omitted": omitted}))

    # --- files ----------------------------------------------------------------------------

    def _save_receipt(self, proc: Proc, state: Finished) -> None:
        directory = self.home / "logs" / "process-results"
        try:
            directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            record = {"id": proc.id, "command": self.redact_command(proc.launch.command), "cwd": proc.launch.cwd,
                      "task_id": proc.owner, "owner_task_id": proc.owner, "session_key": proc.owner,
                      "parent_session_id": proc.owner, "started_at": proc.started, "exit_code": exit_code(state),
                      "completion_reason": completion_reason(state), "termination_source": termination_source(state),
                      "notify_on_complete": proc.notify, "output": self.redact_as(proc.tail.text, proc.launch.command)}
            fs.write_secret(directory / f"{proc.id}.json", fs_json(record))
            _results(self.home)
        except OSError:
            pass

    def _checkpoint(self) -> None:
        """Rewrite this process's entries of `processes.json`, keeping other writers' entries."""
        me = os.getpid()
        mine = [self._entry(p, me) for p in self.all() if p.running]
        ids = {p.id for p in self.all()}

        def change(current: Any) -> list[dict[str, Any]]:
            rows = current if isinstance(current, list) else []
            kept = [r for r in rows if isinstance(r, dict) and r.get("session_id") not in ids]
            return kept + mine
        with contextlib.suppress(OSError, fs.CorruptFile, fs.LockTimeout):
            fs.update_json(self.home / "processes.json", change, default=list)

    def _entry(self, proc: Proc, owner_pid: int) -> dict[str, Any]:
        host = proc.host_id
        ticks = host.start_ticks * os.sysconf("SC_CLK_TCK") // 100 if host and host.start_ticks is not None else None
        return {"session_id": proc.id, "command": self.redact_command(proc.launch.command), "pid": proc.job.pid,
                "pid_scope": "host" if proc.backend == "local" else "sandbox", "host_start_time": ticks,
                "systemd_unit": "", "wsl_chain": False, "cwd": proc.launch.cwd, "started_at": proc.started,
                "task_id": proc.owner, "owner_task_id": proc.owner, "session_key": proc.owner,
                "watcher_platform": "", "watcher_chat_id": "", "watcher_user_id": "", "watcher_user_name": "",
                "watcher_thread_id": "", "watcher_message_id": "", "watcher_interval": 0,
                "parent_session_id": proc.owner, "notify_on_complete": proc.notify, "completion_output_chars": 0,
                "watch_patterns": list(proc.launch.watch), "heartbeat_seconds": proc.launch.heartbeat,
                "persist_on_release": proc.launch.persist, "output_log": "", "owner_pid": owner_pid}


def recover(home: Path) -> list[ProcId]:
    """Settle what a program that died left running in the profile's `processes.json`, so every process it
    started still reaches exactly one finished state. An entry whose owner is provably gone and whose process is
    provably gone (or ran in a sandbox the dead owner held) leaves the file and gets one receipt, `Lost(owner_died)`,
    unless a receipt already says how it ended. Entries of a live owner, and processes still running (a `persist`
    job, an orphan), are left for their owner or the next look. Returns the ids settled. Idempotent."""
    me = os.getpid()
    settled: list[dict[str, object]] = []

    def gone(pid: object) -> bool:
        return isinstance(pid, int) and 0 < pid < 2**31 and pid != me and ProcessId.read(pid) is None

    def change(current: object) -> list[object]:
        rows: list[object] = current if isinstance(current, list) else []
        kept: list[object] = []
        for row in rows:
            if isinstance(row, dict) and _abandoned(row, gone):
                settled.append(row)
            else:
                kept.append(row)
        return kept
    with contextlib.suppress(OSError, fs.CorruptFile, fs.LockTimeout):
        fs.update_json(home / "processes.json", change, default=list)
    directory = home / "logs" / "process-results"
    for row in settled:
        target = directory / f"{row['session_id']}.json"
        if target.exists():
            continue
        state = Lost(cause="owner_died", at=_now())
        fields = ("command", "cwd", "task_id", "owner_task_id", "session_key", "parent_session_id", "started_at")
        record: dict[str, object] = {key: row.get(key) for key in fields}
        record.update(id=row["session_id"], exit_code=exit_code(state), completion_reason=completion_reason(state),
                      termination_source=termination_source(state),
                      notify_on_complete=bool(row.get("notify_on_complete")), output="")
        with contextlib.suppress(OSError):
            directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            fs.write_secret(target, fs_json(record))
    return [proc_id(str(row["session_id"])) for row in settled]


def _abandoned(row: dict[str, object], gone: Callable[[object], bool]) -> bool:
    """A `processes.json` entry whose owner is gone and whose process is gone, or ran in the owner's sandbox."""
    ident = row.get("session_id")
    if not (isinstance(ident, str) and ident.startswith("proc_") and gone(row.get("owner_pid"))):
        return False
    return row.get("pid_scope", "host") != "host" or gone(row.get("pid"))


def _now() -> EpochSeconds:
    return epoch_seconds(time.time())


def fs_json(value: Any) -> str:
    import json

    return json.dumps(value, ensure_ascii=False, indent=2)


def _results(home: Path) -> list[Path]:
    """Saved results, newest first, pruned to 7 days and 64 files."""
    directory = home / "logs" / "process-results"
    cutoff, kept = time.time() - RESULT_KEEP_S, []
    for path in directory.glob("proc_*.json") if directory.is_dir() else ():
        try:
            mtime = path.stat().st_mtime
        except OSError:
            continue
        if mtime < cutoff:
            path.unlink(missing_ok=True)
        else:
            kept.append((mtime, path))
    kept.sort(key=lambda item: (item[0], item[1].name), reverse=True)
    for _, path in kept[RESULT_KEEP_N:]:
        path.unlink(missing_ok=True)
    return [path for _, path in kept[:RESULT_KEEP_N]]


def _survivors(proc: Proc) -> list[ProcessId]:
    members = getattr(proc.job, "members", None)
    return list(members()) if callable(members) else []


# --- wording ----------------------------------------------------------------------------------


def short(command: str) -> str:
    text = " ".join(command.split())
    return text[:77] + "..." if len(text) > 80 else text


def age(seconds: float) -> str:
    s = int(max(0, seconds))
    if s < 60:
        return f"{s}s"
    m, s = divmod(s, 60)
    if m < 60:
        return f"{m}m" + (f"{s}s" if s else "")
    h, m = divmod(m, 60)
    return f"{h}h" + (f"{m}m" if m else "")


def tail_of(text: str, limit: int) -> tuple[str, int]:
    """The last *limit* characters and how many were cut before them."""
    return (text[-limit:], len(text) - limit) if len(text) > limit else (text, 0)


def completion_notice(proc: Proc, state: Finished, text_seen: str, command: str) -> Notice:
    """`main`'s words for a finished process. *text_seen* is the whole retained output, redacted; *command* the
    redacted command line."""
    output, cut = tail_of(text_seen, COMPLETION_CHARS)
    code, reason, source = exit_code(state), completion_reason(state), termination_source(state)
    status = (f"terminated by {source or 'Hermes'}" if reason == "killed"
              else "marked lost because the process backend disappeared" if reason == "lost"
              else "completed normally" if code == 0 else "exited")
    sig = ", SIGTERM" if code in (-15, 143) else ""
    shown = (f"...(first {cut} characters cut — process_manage(action=\"log\", session_id=\"{proc.id}\") has the "
             f"full output)\n{output}") if cut else output
    text = (f"Background process {proc.id} {status} (exit code {code}{sig}).\n"
            f"Command: {command}\nOutput:\n{shown}")
    word = ("Terminated" if reason == "killed" else "Lost" if reason == "lost"
            else "Finished" if code == 0 else "Failed")
    detail = f" (exit {code})" if reason == "exited" and code != 0 else ""
    payload: dict[str, Any] = {"type": "completion", "session_id": proc.id, "session_key": proc.owner,
                               "task_id": proc.owner, "owner_task_id": proc.owner, "command": command,
                               "exit_code": code, "completion_reason": reason,
                               "termination_source": source, "output": output}
    if cut:
        payload["output_cut"] = cut
    payload["started_at"] = proc.started
    return Notice("completion", proc.id, text, f"Background Process {word}{detail}: {short(command)}",
                  payload)
