"""The one way the tools package starts a child process, reads it and ends it (POSIX).

- Every child leads its own session and process group and carries a tag in its environment
  (`HERMES_EXEC_TAG`) that its descendants inherit, so a `setsid`'d or reparented descendant is
  still found.
- A `Child` names its leader by `ProcessId` (pid and start time), never by a bare pid.
- `Child.kill(grace)` sends TERM to every member of the tree, waits out the grace period (TERMing
  members forked meanwhile), then KILLs until none is left, and answers whether it proved that no
  member survives. Members on Linux are read from /proc: descendants by parent links, the leader's
  session, and tagged processes. Each signal goes to one verified incarnation through
  `hermes.core.proc.send_signal`: never a reused pid, never this process or its ancestors, and
  never a process group (so never our own).
- `run` reads stdout (and stderr) through one selector until EOF, the deadline, a line bound or the
  caller's stop: no thread per stream.
"""

import contextlib
import enum
import errno
import os
import selectors
import signal
import subprocess
import sys
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from hermes.core import units
from hermes.core.proc import START_TOLERANCE_TICKS, TICKS_PER_SECOND, ProcessId, send_signal

TAG_VAR = "HERMES_EXEC_TAG"
GRACE_S = 1.0   # TERM, then KILL after this: main's term_grace_s (terminal_backends/local.py)
_LINGER_S = 0.3   # a background child (`server &`) may hold the pipe open past the shell's exit
_TICK_S = 0.05
_STDERR_KEEP = 64 * 1024
_READ = 65536


class Stdin(enum.Enum):
    NULL = "null"        # /dev/null
    PIPE = "pipe"        # a pipe the caller writes (`Child.write`)
    PTY = "pty"          # one pseudo-terminal for stdin, stdout and stderr


@dataclass(frozen=True, slots=True)
class Finished:
    """How a `run` ended. `output` is stdout (with stderr merged unless asked apart)."""

    output: bytes
    stderr: bytes
    returncode: int
    timed_out: bool = False
    interrupted: bool = False      # the caller's stop fired; the tree was killed
    bounded: bool = False          # the line bound was reached; the tree was killed (like `| head`)


@dataclass(frozen=True, slots=True)
class Handed:
    """A `run` whose caller took the still-running child over (`hand_off`): nothing was killed or closed, and
    `output` is what it printed so far. The child is the caller's now (read it, poll it, close it)."""

    child: Child
    output: bytes


def _never() -> bool:
    return False


def _take_tty() -> None:
    """Runs in the forked child after `setsid`: the pty on fd 0 becomes its controlling terminal,
    so ^C written to the pty reaches the foreground job as SIGINT."""
    import fcntl
    import termios

    fcntl.ioctl(0, termios.TIOCSCTTY, 0)


@dataclass(frozen=True, slots=True)
class Tree:
    """A process tree on this host, named by its leader's incarnation and the tag its members inherit: what is
    needed to find and end it again from another program (a backend that restarted and reattached it). *tag* is
    None for a tree another build started (no tag recorded): then only parent links and the session find members."""

    leader: ProcessId
    tag: str | None

    def members(self) -> list[ProcessId]:
        """Every live process of the tree now (the leader included while it runs)."""
        return _members(self.leader, self.tag)

    def kill(self, grace: float = GRACE_S) -> bool:
        """TERM, grace, KILL until the tree is empty. True only when no member is left."""
        return end_tree(self.members, grace)


def end_tree(members: Callable[[], list[ProcessId]], grace: float) -> bool:
    """TERM every member, wait out *grace* (TERMing members forked meanwhile), then KILL until none is left.
    True only when no member is left."""
    signalled: set[ProcessId] = set()
    until = time.monotonic() + max(0.0, grace)
    while live := members():
        for member in live:
            if member not in signalled:
                _signal(member, signal.SIGTERM)
                signalled.add(member)
        if time.monotonic() >= until:
            break
        time.sleep(0.02)
    for _ in range(200):           # each round only shrinks the tree unless a member forked
        if not (live := members()):
            return True
        for member in live:
            _signal(member, signal.SIGKILL)
        time.sleep(0.01)
    return not members()


class Child:
    """A started process tree. `fd` is where its output is read; `stdin` where input goes (pipe or
    pty master; None for /dev/null)."""

    __slots__ = ("_err", "_popen", "fd", "id", "pty", "stdin", "tag")

    def __init__(self, popen: subprocess.Popen[bytes], tag: str, fd: int, err: int | None,
                 stdin: int | None, pty: bool) -> None:
        self._popen, self.tag, self.fd, self._err, self.stdin, self.pty = popen, tag, fd, err, stdin, pty
        self.id = ProcessId.read(popen.pid) or ProcessId(popen.pid)

    @property
    def err_fd(self) -> int | None:
        return self._err

    def poll(self) -> int | None:
        """The leader's exit status once it has exited (negative: killed by that signal)."""
        return self._popen.poll()

    def wait(self, timeout: float | None = None) -> int | None:
        try:
            return self._popen.wait(timeout)
        except subprocess.TimeoutExpired:
            return None

    def write(self, data: bytes) -> int:
        if self.stdin is None:
            raise BrokenPipeError(errno.EPIPE, "the process has no stdin")
        return os.write(self.stdin, data)

    def close_stdin(self) -> None:
        if self.stdin is not None and not self.pty:
            os.close(self.stdin)
            self.stdin = None

    def members(self) -> list[ProcessId]:
        """Every live process of the tree now (the leader included while it runs)."""
        self._popen.poll()
        return _members(self.id, self.tag)

    @property
    def tree(self) -> Tree:
        return Tree(self.id, self.tag)

    def kill(self, grace: float = GRACE_S) -> bool:
        """TERM, grace, KILL until the tree is empty. True only when no member is left."""
        return end_tree(self.members, grace)

    def close(self) -> None:
        """Release the descriptors (the process is not touched)."""
        for fd in {self.fd, self._err, self.stdin} - {None}:
            assert fd is not None
            with contextlib.suppress(OSError):
                os.close(fd)
        self.stdin = self._err = None
        self._popen.poll()


def spawn(argv: Sequence[str], *, cwd: str, env: Mapping[str, str], stdin: Stdin = Stdin.NULL,
          merge: bool = True) -> Child:
    """Start *argv* in its own session with *env* exactly (plus the tag). Raises `OSError` when it
    cannot start."""
    tag = uuid.uuid4().hex
    child_env = {**env, TAG_VAR: tag}
    if stdin is Stdin.PTY:
        return _spawn_pty(argv, cwd, child_env, tag)
    popen = subprocess.Popen(
        list(argv), cwd=cwd, env=child_env, start_new_session=True,
        stdin=subprocess.PIPE if stdin is Stdin.PIPE else subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT if merge else subprocess.PIPE)
    assert popen.stdout is not None
    out = os.dup(popen.stdout.fileno())
    err = os.dup(popen.stderr.fileno()) if popen.stderr is not None else None
    wfd = os.dup(popen.stdin.fileno()) if popen.stdin is not None else None
    for pipe in (popen.stdout, popen.stderr, popen.stdin):
        if pipe is not None:
            pipe.close()
    for fd in (out, err, wfd):
        if fd is not None:
            os.set_blocking(fd, False)
    return Child(popen, tag, out, err, wfd, pty=False)


def _spawn_pty(argv: Sequence[str], cwd: str, env: dict[str, str], tag: str) -> Child:
    import fcntl
    import struct
    import termios

    master, slave = os.openpty()
    try:
        fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 80, 0, 0))
        popen = subprocess.Popen(list(argv), cwd=cwd, env={"TERM": "xterm", **env}, start_new_session=True,
                                 stdin=slave, stdout=slave, stderr=slave, preexec_fn=_take_tty)
    except BaseException:
        os.close(master)
        raise
    finally:
        os.close(slave)
    os.set_blocking(master, False)
    return Child(popen, tag, master, None, master, pty=True)


def read_some(fd: int) -> bytes | None:
    """What is readable on *fd* now: bytes, b"" when nothing is ready, None at EOF (a pty master
    reports the closed slave as EIO)."""
    try:
        chunk = os.read(fd, _READ)
    except BlockingIOError:
        return b""
    except OSError as exc:
        if exc.errno == errno.EIO:
            return None
        raise
    return chunk or None


def run(argv: Sequence[str], *, cwd: str, env: Mapping[str, str], timeout: float,
        stop: Callable[[], bool] = _never, stdin: bytes | None = None, merge: bool = True,
        max_lines: int | None = None, grace: float = GRACE_S) -> Finished:
    """Run *argv* to its end, the deadline (exit 124), *stop* (exit 130) or *max_lines* stdout lines
    (exit 0). In the last three cases the whole tree is killed. *stdin* bytes are fed and closed."""
    child = spawn(argv, cwd=cwd, env=env, stdin=Stdin.NULL if stdin is None else Stdin.PIPE, merge=merge)
    ran = wait_or_hand(child, units.seconds(timeout), stop=stop, feed=stdin or b"", max_lines=max_lines, grace=grace)
    assert isinstance(ran, Finished)   # nobody can take it over without `hand_off`
    return ran


def wait_or_hand(child: Child, timeout: units.Seconds, *, stop: Callable[[], bool] = _never,
                 hand_off: Callable[[], bool] = _never, feed: bytes = b"", max_lines: int | None = None,
                 grace: float = GRACE_S) -> Finished | Handed:
    """Drain *child* as `run` does. Once *hand_off* answers True while it runs, the still-running child and its
    output so far are returned (`Handed`) instead of waited for: `main`'s yield to the background (463292351f)."""
    try:
        try:
            out, err, why = _pump(child, time.monotonic() + timeout, stop, feed, max_lines, hand_off)
        except BaseException:
            # The child owns a separate process group, so Ctrl+C only reached its caller.
            child.kill(grace)
            raise
        if why == "hand_off":
            return Handed(child, out)
        if why is not None:
            child.kill(grace)
    except BaseException:
        child.close()
        raise
    child.close()
    code = child.wait()
    assert code is not None
    if why == "stop":
        return Finished(out, err, 130, interrupted=True)
    if why == "deadline":
        return Finished(out, err, 124, timed_out=True)
    return Finished(out, err, 0 if why == "bound" else code, bounded=why == "bound")


def _pump(child: Child, deadline: float, stop: Callable[[], bool], feed: bytes,
          max_lines: int | None, hand_off: Callable[[], bool] = _never) -> tuple[bytes, bytes, str | None]:
    """Drain the child's output until EOF (plus a short linger once the leader exits). Returns
    (stdout, stderr, why it stopped early: "deadline", "stop", "bound", "hand_off", or None)."""
    sel = selectors.DefaultSelector()
    bufs = {child.fd: bytearray()}
    sel.register(child.fd, selectors.EVENT_READ)
    if child.err_fd is not None:
        bufs[child.err_fd] = bytearray()
        sel.register(child.err_fd, selectors.EVENT_READ)
    if child.stdin is not None:
        sel.register(child.stdin, selectors.EVENT_WRITE)
    exited_at: float | None = None
    try:
        while True:
            now = time.monotonic()
            if now >= deadline:
                return bytes(bufs[child.fd]), bytes(bufs.get(child.err_fd or -1, b"")), "deadline"
            if stop():
                return bytes(bufs[child.fd]), bytes(bufs.get(child.err_fd or -1, b"")), "stop"
            if exited_at is None and child.poll() is not None:
                exited_at = now
            if exited_at is None and hand_off():
                return bytes(bufs[child.fd]), bytes(bufs.get(child.err_fd or -1, b"")), "hand_off"
            if exited_at is not None and (now - exited_at > _LINGER_S or not sel.get_map()):
                break
            if not sel.get_map():
                time.sleep(_TICK_S)
            for key, _ in sel.select(min(_TICK_S, max(0.0, deadline - now))) if sel.get_map() else ():
                feed = _service(sel, child, key.fd, bufs, feed)
            if max_lines is not None and bufs[child.fd].count(b"\n") >= max_lines:
                return bytes(bufs[child.fd]), bytes(bufs.get(child.err_fd or -1, b"")), "bound"
    finally:
        sel.close()
    return bytes(bufs[child.fd]), bytes(bufs.get(child.err_fd or -1, b"")), None


def _service(sel: selectors.BaseSelector, child: Child, fd: int, bufs: dict[int, bytearray], feed: bytes) -> bytes:
    """One ready descriptor: write the next stdin slice, or read output. Returns the unsent stdin."""
    if fd == child.stdin:
        try:
            feed = feed[os.write(fd, feed[:_READ]):] if feed else b""
        except (BrokenPipeError, BlockingIOError) as exc:
            feed = feed if isinstance(exc, BlockingIOError) else b""
        if not feed:
            sel.unregister(fd)
            child.close_stdin()
        return feed
    chunk = read_some(fd)
    if chunk is None:
        sel.unregister(fd)
    elif fd == child.fd or len(bufs[fd]) < _STDERR_KEEP:
        bufs[fd] += chunk
    return feed


# --- the tree --------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Row:
    pid: int
    ppid: int
    sid: int
    start: int          # ticks of 10 ms since boot, as `ProcessId` counts them
    zombie: bool


def _table() -> dict[int, _Row]:
    rows: dict[int, _Row] = {}
    hz = os.sysconf("SC_CLK_TCK")
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            with open(f"/proc/{name}/stat", "rb") as handle:
                fields = handle.read().rsplit(b")", 1)[1].split()
        except (OSError, IndexError):
            continue
        rows[int(name)] = _Row(int(name), int(fields[1]), int(fields[3]),
                               int(fields[19]) * TICKS_PER_SECOND // hz, fields[0] in (b"Z", b"X"))
    return rows


def _tagged(pid: int, needle: bytes) -> bool:
    try:
        with open(f"/proc/{pid}/environ", "rb") as handle:
            return needle in b"\0" + handle.read()
    except OSError:
        return False


def _members(leader: ProcessId, tag: str | None) -> list[ProcessId]:
    if not sys.platform.startswith("linux") or not os.path.isdir("/proc/self"):
        return _group_members(leader)
    rows, here = _table(), ProcessId.current()
    exempt = _ancestry(rows, os.getpid())
    first = leader.start_ticks
    held = rows.get(leader.pid)
    leader_live = held is not None and not held.zombie and (
        first is None or abs(held.start - first) <= START_TOLERANCE_TICKS)
    # The kernel keeps a session id from reuse while the session has a member; once no process
    # holds the leader's pid, its number names our session or nobody's.
    session_ours = leader_live or held is None
    needle = f"\0{TAG_VAR}={tag}\0".encode() if tag else None
    found: set[int] = set()
    for row in rows.values():
        if row.zombie or row.pid in exempt or (first is not None and row.start + START_TOLERANCE_TICKS < first):
            continue
        if (row.pid == leader.pid and leader_live) or (session_ours and row.sid == leader.pid) \
                or (needle is not None and _tagged(row.pid, needle)):
            found.add(row.pid)
    grew = True
    while grew:                   # descendants by parent links (a child starts after its parent)
        grew = False
        for row in rows.values():
            if row.pid not in found and row.ppid in found and not row.zombie and row.pid not in exempt \
                    and row.start + START_TOLERANCE_TICKS >= rows[row.ppid].start:
                found.add(row.pid)
                grew = True
    return [ProcessId(pid, rows[pid].start, here.boot_id, here.pidns) for pid in sorted(found)]


def _ancestry(rows: dict[int, _Row], pid: int) -> set[int]:
    chain: set[int] = set()
    while pid > 0 and pid not in chain:
        chain.add(pid)
        pid = rows[pid].ppid if pid in rows else 0
    return chain


def _group_members(leader: ProcessId) -> list[ProcessId]:
    """Without /proc the tree is the leader's process group, reported through the leader. The group
    number cannot be reused while the group has a member, and it is never ours (`setsid`)."""
    if leader.pid == os.getpgrp():
        return []
    try:
        os.killpg(leader.pid, 0)
    except (ProcessLookupError, PermissionError):
        return []
    return [leader]


def _signal(member: ProcessId, sig: int) -> None:
    try:
        if sys.platform.startswith("linux"):
            send_signal(member, sig)
        elif member.pid != os.getpgrp():
            os.killpg(member.pid, sig)
    except (ProcessLookupError, PermissionError):
        pass
