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
import json
import os
import select
import threading
import time
from collections.abc import Callable, Mapping, Set
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from hermes.core import fs
from hermes.core.background import (
    TAIL_CHARS,
    Finished,
    Lost,
    Output,
    OutputChunk,
    Process,
    ProcId,
    Running,
    Signalled,
    StartedBy,
    StopSource,
    Watch,
    completion_reason,
    ended,
    exit_code,
    new_proc_id,
    proc_id,
    termination_source,
)
from hermes.core.home import Home
from hermes.core.json import as_int, as_str, as_strings
from hermes.core.proc import START_TOLERANCE_TICKS, TICKS_PER_SECOND, ProcessId
from hermes.core.redact import Mode, Redactor
from hermes.core.text import strip_ansi
from hermes.core.units import EpochSeconds, epoch_seconds
from hermes.tools.exec.backends.contract import Backend, BackendError, ExitUnseen, Job
from hermes.tools.exec.backends.local import ReattachedJob, still_running
from hermes.tools.exec.completion import Completion, Notice
from hermes.tools.exec.output import redaction_source
from hermes.tools.exec.results import Receipt, made_by, prune_results, receipts, tail_of
from hermes.tools.exec.spawn import Tree

KEEP_CHARS = 200_000
COMPLETION_CHARS = TAIL_CHARS
_LINGER_S = 0.3
_WATCH_SPACING_S = 15.0
_WATCH_STRIKES = 3
_WATCH_LIFETIME = 8
_HEARTBEAT_MIN = 60
_RETAINED = 64                         # processes a conversation keeps in memory (main MAX_PROCESSES)
_FINISHED_TTL_S = 1800.0               # a finished one is forgotten this long after it started (main)
_OUTPUT_EVERY_S = 0.5                  # what a process printed reaches a follower at most this often
_LINE_IDLE_S = 2.0                     # an unfinished line this quiet is sent as it is (a prompt, a progress bar)
_LINE_MAX = 4096                       # and an unfinished line this long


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
    call: str = ""                     # the tool call that started it ("" outside one)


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
        self.receipt: Path | None = None
        self.consumed = False                   # a wait, log, kill or acknowledged poll took the result
        self.notify = launch.notify
        self.quiet_checks, self.last_total = 0, 0
        self.watch_hits, self.watch_last, self.watch_strikes, self.watch_suppressed = 0, 0.0, 0, 0
        self.watch_off = not launch.watch
        self.watch_why = ""                     # why watching stopped, once it has
        self.beat_seq, self.beat_next, self.beat_total = 0, self.started + max(launch.heartbeat, _HEARTBEAT_MIN), 0
        self.last_read = 0.0
        self.reattached: float | None = None   # when this program took it over from a dead one
        self.told, self.told_at, self.printed_at = 0, 0.0, 0.0  # output a follower has (offset), and when

    @property
    def watch(self) -> Watch:
        return Watch(patterns=self.launch.watch, hits=self.watch_hits,
                     off=self.watch_why if self.launch.watch and self.watch_off else None)

    @property
    def running(self) -> bool:
        return self.completion.get() is None


@dataclass(slots=True)
class _Flags:
    closed: bool = False


class Processes:
    """The background processes of one conversation. Live masking follows the profile.
    Persistent files always use forced masking, including checkpoints and watch patterns.
    """

    def __init__(self, *, home: Home, owner: str, redactor: Redactor, grace: float,
                 observe: Callable[[Process], None] | None = None,
                 printed: Callable[[], Callable[[OutputChunk], None] | None] | None = None,
                 posted: Callable[[], None] | None = None) -> None:
        self.home, self.owner, self.redactor, self.grace = home, owner, redactor, grace
        self.observe = observe              # told the value at start, at the end, at each watch match
        self.printed = printed              # who is told what a process prints now (throttled, whole lines, redacted)
        self.posted = posted                # told after each notice is left for the conversation
        self._procs: dict[str, Proc] = {}
        self._lock = threading.Lock()
        self._inbox: collections.deque[Notice] = collections.deque()
        self._arrived = threading.Condition()
        self._monitor: threading.Thread | None = None
        self._flags = _Flags()

    def redact_as(self, text: str, command: str, *, force: bool = False) -> str:
        mode = Mode(source=redaction_source(command), force=force)
        return str(self.redactor.redact(strip_ansi(text), mode))

    def redact_command(self, text: str, *, force: bool = False) -> str:
        return str(self.redactor.redact(text, Mode(force=force)))

    # --- starting and finding -------------------------------------------------------------

    def start(self, backend: Backend, script: str, launch: Launch) -> Proc:
        """Start *script* in the background. Raises `OSError` or `BackendError` when it cannot."""
        job = backend.start(script, cwd=launch.cwd, pty=launch.pty)
        return self._track(Proc(new_proc_id(), launch, job, self.owner, backend.name))

    def hand(self, job: Job, launch: Launch, printed: bytes, backend: str) -> Proc:
        """Take over a foreground command that is still running (a person's message arrived while it ran: `main`'s
        yield to the background, 463292351f): tracked like one started in the background, its output so far kept."""
        proc = Proc(new_proc_id(), launch, job, self.owner, backend)
        proc.tail.feed(printed)
        return self._track(proc)

    def adopt(self, orphan: Orphan) -> Proc:
        """Take over a process a dead program left running (`claim`): watched and stoppable like any other, ending
        `Lost(exit_unseen)` when it ends by itself (its exit status went to the dead program). It prints to nobody
        now, so nothing is read and no watch pattern can match; and, as `main`, the model is not told of its end
        (no completion was collected): surfaces see the value change."""
        proc = Proc(orphan.id, orphan.launch, ReattachedJob(orphan.tree), orphan.owner, orphan.backend)
        proc.started, proc.reattached = orphan.started, time.time()
        proc.eof, proc.notify = True, False
        if orphan.launch.watch:
            proc.watch_off, proc.watch_why = True, "its output cannot be read since it was reattached"
        return self._track(proc)

    def _track(self, proc: Proc) -> Proc:
        proc.completion.subscribe(lambda outcome: self._finished(proc, outcome))
        with self._lock:
            self._forget_old()
            self._procs[proc.id] = proc
            if self._monitor is None or not self._monitor.is_alive():
                self._monitor = threading.Thread(target=self._watch, name=f"hermes-processes-{self.owner[:8]}",
                                                 daemon=True)
                self._monitor.start()
        self._checkpoint()
        self._tell(proc)
        return proc

    def _forget_old(self) -> None:
        """Under the lock, before one more is tracked: a finished process whose result is saved leaves memory
        `_FINISHED_TTL_S` after it started, and the oldest such one leaves when `_RETAINED` are held (`main`
        `_prune_if_needed`). Its result stays readable by id from the saved receipt (`receipt`); a running one, or one
        whose receipt could not be written, is never forgotten."""
        now = time.time()
        done = [p for p in self._procs.values() if not p.running and p.receipt is not None]
        gone = {p.id for p in done if now - p.started > _FINISHED_TTL_S}
        rest = [p for p in done if p.id not in gone]
        if len(self._procs) - len(gone) >= _RETAINED and rest:
            # The oldest is the first tracked (the dict keeps that order), never the smallest wall-clock start: a
            # clock stepped back (WSL after a resume, an NTP correction) would make a newer one look older.
            gone.add(rest[0].id)
        for key in gone:
            del self._procs[key]

    def value(self, proc: Proc) -> Process:
        """The process as every surface shows it: state, output by reference with a redacted tail."""
        with proc.lock:
            held, seen = proc.tail.text, proc.tail.total
        finished = proc.completion.get()
        shown = self.redact_as(held, proc.launch.command)
        tail, cut = tail_of(shown, TAIL_CHARS)
        receipt = str(proc.receipt) if proc.receipt else None
        launch = proc.launch
        return Process(id=proc.id, command=self.redact_command(launch.command), cwd=launch.cwd, backend=proc.backend,
                       pty=launch.pty, started_by=StartedBy(session=proc.owner, turn=proc.turn,
                                                            call=made_by(launch.call)),
                       started_at=epoch_seconds(proc.started), notify=proc.notify, heartbeat_s=launch.heartbeat,
                       persist=launch.persist, state=finished or Running(since=epoch_seconds(proc.started)),
                       output=Output(seen=seen, kept=len(held), tail=tail, tail_cut=cut, truncated=seen > len(held),
                                     receipt=receipt, read=proc.consumed), watch=proc.watch,
                       reattached_at=epoch_seconds(proc.reattached) if proc.reattached is not None else None)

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

    def receipt(self, ref: str) -> Receipt | None:
        """A finished process's saved result, from this conversation only."""
        want = ref if ref.startswith("proc_") else f"proc_{ref}"
        if len(want) < len("proc_") + 4:
            return None
        found = list(receipts(self.home.path, {self.owner}, want))
        return found[0] if len(found) == 1 else None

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
            if isinstance(code, ExitUnseen):
                self._publish(proc, Lost(cause="exit_unseen", at=_now()))
                return proc.completion.get()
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
            proc.printed_at = time.monotonic()

    def follow(self, proc: Proc, after: int) -> OutputChunk:
        """What *proc* printed from offset *after* (characters printed, `Output.seen`) to its last whole line,
        redacted; what was dropped before anyone asked is a `gap`, never invented. An unfinished line is held back
        until it ends, grows past `_LINE_MAX`, stays quiet `_LINE_IDLE_S`, or the process finishes."""
        finished = self.settle(proc) is not None
        with proc.lock:
            held, seen, quiet = proc.tail.text, proc.tail.total, time.monotonic() - proc.printed_at
        first = seen - len(held)           # the offset of the oldest character held
        start = min(max(after, first), seen)
        text = held[start - first:]
        if not finished and quiet < _LINE_IDLE_S and (cut := text.rfind("\n") + 1) < len(text) \
                and len(text) - cut < _LINE_MAX:
            text = text[:cut]
        return OutputChunk(process=proc.id, offset=start, next=start + len(text), text=self.redact_as(
            text, proc.launch.command) if text else "", gap=start > after, done=finished and start + len(text) == seen)

    def _tell_output(self, proc: Proc, *, final: bool = False) -> None:
        """Hand the follower what *proc* printed since the last time, at most every `_OUTPUT_EVERY_S` (and once more,
        `done`, at its end). While nobody follows, nothing is redacted or sent: the next follower starts at the
        newest line end (what came before is `processes.follow`'s to read)."""
        if not final and time.monotonic() - proc.told_at < _OUTPUT_EVERY_S:
            return
        observe = self.printed() if self.printed is not None else None
        if observe is None:
            with proc.lock:
                held, seen = proc.tail.text, proc.tail.total
            proc.told = seen - (len(held) - held.rfind("\n") - 1)
            return
        chunk = self.follow(proc, proc.told)
        if chunk.text or chunk.done or chunk.gap:
            proc.told, proc.told_at = chunk.next, time.monotonic()
            observe(chunk)

    def _publish(self, proc: Proc, state: Finished) -> None:
        proc.completion.set_once(state)

    def wait(self, proc: Proc, timeout: float, stop: Callable[[], bool]) -> Finished | None:
        until = time.monotonic() + timeout
        while (outcome := self.settle(proc)) is None:
            if stop() or time.monotonic() >= until:
                return None
            proc.completion.wait(min(0.1, max(0.0, until - time.monotonic())))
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

    def next(self, timeout: float | None) -> Notice | None:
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
        if self.posted is not None:
            self.posted()

    # --- the monitor ----------------------------------------------------------------------

    def _watch(self) -> None:
        while running := [p for p in self.all() if p.running]:
            fds = {fd: p for p in running if (fd := p.job.fileno()) is not None and not p.eof}
            try:
                ready = select.select(list(fds), [], [], 0.25)[0] if fds else []
            except (OSError, ValueError):
                ready = []
            if not fds:
                time.sleep(0.25)
            now = time.monotonic()
            for proc in running:
                due = proc.job.fileno() is None and now - proc.last_read >= proc.job.interval
                if due or proc.job.fileno() in ready or proc.eof or proc.job.poll() is not None:
                    self.settle(proc)
                if proc.running:
                    self._tell_output(proc)
                self._beat(proc)

    def _finished(self, proc: Proc, state: Finished) -> None:
        proc.job.release()
        self._tell_output(proc, final=True)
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

    def consume(self, proc: Proc) -> None:
        """Remember that the model took this result. A read does not extend receipt retention."""
        with proc.lock:
            if proc.consumed:
                return
            proc.consumed = True
            state = proc.completion.get()
            path = proc.receipt
            if state is None or path is None or path.is_symlink():
                return
            with contextlib.suppress(OSError):
                before = path.stat()
                self._save_receipt(proc, state)
                os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))

    # --- files ----------------------------------------------------------------------------

    def _save_receipt(self, proc: Proc, state: Finished) -> None:
        try:
            directory = self.home.mkdir("logs", "process-results")
            record = {"id": proc.id, "command": self.redact_command(proc.launch.command, force=True),
                      "cwd": proc.launch.cwd, "backend": proc.backend, "pty": proc.launch.pty,
                      "turn": proc.turn, "tool_call_id": proc.launch.call, "reattached_at": proc.reattached,
                      "exited_at": state.at, "heartbeat_seconds": proc.launch.heartbeat,
                      "persist_on_release": proc.launch.persist, "consumed": proc.consumed,
                      "output_seen": proc.tail.total, "output_kept": len(proc.tail.text),
                      "watch_patterns": [self.redact_command(p, force=True) for p in proc.launch.watch],
                      "watch_hits": proc.watch.hits, "watch_off": proc.watch.off,
                      "task_id": proc.owner, "owner_task_id": proc.owner, "session_key": proc.owner,
                      "parent_session_id": proc.owner, "started_at": proc.started, "exit_code": exit_code(state),
                      "completion_reason": completion_reason(state), "termination_source": termination_source(state),
                      "notify_on_complete": proc.notify,
                      "output": self.redact_as(proc.tail.text, proc.launch.command, force=True)}
            proc.receipt = fs.write_secret(directory / f"{proc.id}.json", fs_json(record))
            prune_results(self.home.path)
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
            fs.update_json(self.home.path / "processes.json", change, default=list, mode=0o600)

    def _entry(self, proc: Proc, owner_pid: int) -> dict[str, Any]:
        """`main`'s entry, plus what a later program needs to reattach the process: the tree's identity (`host_id`,
        `exec_tag`) and how it was started (`backend`, `pty`, `turn`, `tool_call_id`). `main` ignores the extra keys."""
        tree = proc.job.tree
        host = tree.leader if tree is not None else None
        ticks = host.start_ticks * os.sysconf("SC_CLK_TCK") // TICKS_PER_SECOND \
            if host and host.start_ticks is not None else None
        return {"session_id": proc.id, "command": self.redact_command(proc.launch.command, force=True),
                "pid": proc.job.pid,
                "pid_scope": "host" if tree is not None else "sandbox", "host_start_time": ticks,
                "systemd_unit": "", "wsl_chain": False, "cwd": proc.launch.cwd, "started_at": proc.started,
                "task_id": proc.owner, "owner_task_id": proc.owner, "session_key": proc.owner,
                "watcher_platform": "", "watcher_chat_id": "", "watcher_user_id": "", "watcher_user_name": "",
                "watcher_thread_id": "", "watcher_message_id": "", "watcher_interval": 0,
                "parent_session_id": proc.owner, "notify_on_complete": proc.notify, "completion_output_chars": 0,
                "watch_patterns": [self.redact_command(p, force=True) for p in proc.launch.watch],
                "heartbeat_seconds": proc.launch.heartbeat,
                "persist_on_release": proc.launch.persist, "output_log": "", "owner_pid": owner_pid,
                "backend": proc.backend, "pty": proc.launch.pty, "turn": proc.turn, "tool_call_id": proc.launch.call,
                "host_id": host.to_json() if host is not None else None,
                "exec_tag": tree.tag if tree is not None else None}


@dataclass(frozen=True, slots=True)
class Orphan:
    """A process a dead program started and left running on this host, as its `processes.json` entry recorded it:
    what `Processes.adopt` needs to take it over."""

    id: ProcId
    owner: str
    """The conversation (session id) that started it."""
    launch: Launch
    tree: Tree
    started: float
    backend: str


def orphaned(home: Path, owners: Set[str]) -> bool:
    """Whether a dead program left processes of these conversations in `processes.json` (read only): the next
    owner of the conversation should `reattach` them."""
    try:
        rows = fs.read_json(home / "processes.json")
    except OSError:
        return False
    me = os.getpid()
    return isinstance(rows, list) and any(
        isinstance(row, dict) and row.get("task_id") in owners and _gone(row.get("owner_pid"), me) for row in rows)


def claim(home: Path, owners: Set[str]) -> list[Orphan]:
    """Take over, in `processes.json`, every process of these conversations whose owner died while it still runs
    here (the same incarnation, by `main`'s rule: 7550800d8b): its entry now names this program as owner, so no
    other program takes it too. Run `recover` first: what is gone is settled there. Returns what to `adopt`."""
    me = os.getpid()
    taken: list[Orphan] = []

    def change(current: object) -> list[object]:
        rows: list[object] = current if isinstance(current, list) else []
        out: list[object] = []
        for row in rows:
            orphan = _orphan(row, owners, me) if isinstance(row, dict) else None
            if orphan is not None and isinstance(row, dict):
                taken.append(orphan)
                row = {**row, "owner_pid": me, "host_id": orphan.tree.leader.to_json()}
            out.append(row)
        return out
    with contextlib.suppress(OSError, fs.CorruptFile, fs.LockTimeout):
        fs.update_json(home / "processes.json", change, default=list, mode=0o600)
    return taken


def _gone(pid: object, me: int) -> bool:
    return isinstance(pid, int) and 0 < pid < 2**31 and pid != me and ProcessId.read(pid) is None


def _leader(row: Mapping[str, object]) -> ProcessId | None:
    """The incarnation a host entry names, when it may still run: from this build's `host_id`, or from `main`'s
    `pid` + `host_start_time` (clock ticks) checked against what runs under the pid now; None when it is gone or
    the pid was reused."""
    recorded = row.get("host_id")
    if isinstance(recorded, dict):
        try:
            leader = ProcessId.parse(recorded)
        except (TypeError, ValueError, KeyError):
            return None
        return leader if still_running(leader) else None
    pid = row.get("pid")
    if not isinstance(pid, int) or not 0 < pid < 2**31 or (live := ProcessId.read(pid)) is None:
        return None
    ticks = as_int(row.get("host_start_time"))
    if ticks is None or live.start_ticks is None:
        return live                    # no baseline: liveness alone, as `main`
    expected = ticks * TICKS_PER_SECOND // os.sysconf("SC_CLK_TCK")
    return live if abs(expected - live.start_ticks) <= START_TOLERANCE_TICKS else None


def _orphan(row: Mapping[str, object], owners: Set[str], me: int) -> Orphan | None:
    ident, owner = as_str(row.get("session_id")), as_str(row.get("task_id"))
    if ident is None or owner not in owners or row.get("pid_scope", "host") != "host" \
            or not _gone(row.get("owner_pid"), me):
        return None
    try:
        process = proc_id(ident)
    except ValueError:
        return None
    leader = _leader(row)
    started = row.get("started_at")
    if leader is None or owner is None or not isinstance(started, int | float):
        return None
    tag = as_str(row.get("exec_tag"))
    launch = Launch(command=as_str(row.get("command")) or "", cwd=as_str(row.get("cwd")) or "",
                    notify=row.get("notify_on_complete") is True, watch=as_strings(row.get("watch_patterns")) or (),
                    heartbeat=as_int(row.get("heartbeat_seconds")) or 0, persist=row.get("persist_on_release") is True,
                    pty=row.get("pty") is True, turn=as_int(row.get("turn")) or 0,
                    call=as_str(row.get("tool_call_id")) or "")
    return Orphan(id=process, owner=owner, launch=launch, tree=Tree(leader, tag or None), started=float(started),
                  backend=as_str(row.get("backend")) or "local")


def recover(home: Path) -> list[ProcId]:
    """Settle what a program that died left behind in the profile's `processes.json`, so every process it started
    still reaches exactly one finished state. An entry whose owner is provably gone and whose process is gone too
    (exited, or its pid now names another process), or ran in a sandbox the dead owner held, leaves the file and
    gets one receipt, `Lost(owner_died)`, unless a receipt already says how it ended. Entries of a live owner, and
    processes still running, are left: the next owner of their conversation reattaches them (`claim`). Returns the
    ids settled. Idempotent."""
    me = os.getpid()
    settled: list[dict[str, object]] = []

    def change(current: object) -> list[object]:
        rows: list[object] = current if isinstance(current, list) else []
        kept: list[object] = []
        for row in rows:
            if isinstance(row, dict) and _abandoned(row, me):
                settled.append(row)
            else:
                kept.append(row)
        return kept
    with contextlib.suppress(OSError, fs.CorruptFile, fs.LockTimeout):
        fs.update_json(home / "processes.json", change, default=list, mode=0o600)
    directory = home / "logs" / "process-results"
    for row in settled:
        target = directory / f"{row['session_id']}.json"
        if target.exists():
            continue
        state = Lost(cause="owner_died", at=_now())
        fields = ("command", "cwd", "task_id", "owner_task_id", "session_key", "parent_session_id", "started_at")
        record: dict[str, object] = {key: row.get(key) for key in fields}
        record["command"] = str(Redactor().redact(str(row.get("command") or ""), Mode(force=True)))
        record.update(id=row["session_id"], exit_code=exit_code(state), exited_at=state.at,
                      completion_reason=completion_reason(state),
                      termination_source=termination_source(state),
                      notify_on_complete=bool(row.get("notify_on_complete")), output="")
        with contextlib.suppress(OSError):
            Home.at(home).mkdir("logs", "process-results")
            fs.write_secret(target, fs_json(record))
    return [proc_id(str(row["session_id"])) for row in settled]


def _abandoned(row: Mapping[str, object], me: int) -> bool:
    """A `processes.json` entry whose owner is gone and whose process is gone (or reused), or ran in the owner's
    sandbox."""
    ident = row.get("session_id")
    if not isinstance(ident, str):
        return False
    try:
        proc_id(ident)
    except ValueError:
        return False
    if not _gone(row.get("owner_pid"), me):
        return False
    return row.get("pid_scope", "host") != "host" or _leader(row) is None


def _now() -> EpochSeconds:
    return epoch_seconds(time.time())


def fs_json(value: Any) -> str:

    return json.dumps(value, ensure_ascii=False, indent=2)


def _survivors(proc: Proc) -> list[ProcessId]:
    tree = proc.job.tree
    return tree.members() if tree is not None else []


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
