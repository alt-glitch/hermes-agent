"""Logging for every Hermes process: one set of files per home, written off the caller's thread.

- `setup()` puts one handler on the root logger. It stamps each record with what only the
  emitting thread knows, the session tag and the home bound in its context (`home.bound()`, a
  context-variable read: no filesystem call per record), and queues it.
- One listener thread owns every open file. It routes a record to its home's files, or to the
  process home's when that home cannot hold logs (released, tombstoned, deleted, not a Hermes
  home), formats it with the injected formatter (redaction) while that home is bound, and writes
  it. Release and shutdown run on that thread between two records, so no record is in flight
  while a file closes, and no lock is shared with `logging` itself.
- Logging never brings a home back: `logs/` is made with a leaf mkdir once the home is found
  live, so a home deleted meanwhile stays deleted and its record falls back.
- `log_files()` names the files and their rotation; `FORMAT` is the line `hermes logs` parses.
"""

import atexit
import contextlib
import io
import logging
import os
import queue
import sys
import threading
import time
import traceback
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from hermes.core.home import Home, ProfileState, Tomb, bind, bound, has_identity
from hermes.core.owner import Background, Job, Stop

if sys.platform == "win32":
    # Windows cannot rename a file another process holds open (WinError 32): every Hermes process appends to
    # the same logs, so rotation there goes through concurrent-log-handler's cross-process lock, as `main`.
    from concurrent_log_handler import ConcurrentRotatingFileHandler

FORMAT: Final = "%(asctime)s %(levelname)s%(session_tag)s %(name)s: %(message)s"
VERBOSE_FORMAT: Final = "%(asctime)s - %(name)s - %(levelname)s%(session_tag)s - %(message)s"
LOGS_DIR: Final = "logs"
MB: Final = 1024 * 1024

# Logger-name prefixes per component: gateway.log and gui.log keep theirs, `hermes logs --component`
# filters by them. Modules that moved out of `tools/` or `gateway/` keep the component users know.
COMPONENT_PREFIXES: Final = {
    # memory_caller_scope: a multiplexed gateway's memory-provider refusals, read in gateway.log.
    "gateway": ("gateway", "hermes_plugins", "plugins.platforms", "agent.memory_caller_scope"),
    "agent": ("agent", "run_agent", "model_tools"),
    "tools": ("tools", "browser", "speech", "utils.url_safety", "approval", "bots", "terminal_backends"),
    "cli": ("hermes_cli", "cli"),
    "cron": ("cron",),
    "gui": ("hermes_cli.web_server", "hermes_cli.pty_bridge", "hermes_cli.desktop", "tui_gateway", "uvicorn"),
}

NOISY_LOGGERS: Final = (
    "openai", "openai._base_client", "httpx", "httpx2", "httpcore", "asyncio", "hpack", "hpack.hpack",
    "grpc", "modal", "urllib3", "urllib3.connectionpool", "websockets", "charset_normalizer", "markdown_it",
)


# --- names and session tags ------------------------------------------------------------------


def canonical_logger_name(name: str) -> str:
    """*name* without the `hermes.` package prefix, so a module keeps its component and its
    printed name whether it runs under its top-level name or inside the package."""
    return name.removeprefix("hermes.")


def display_record(record: logging.LogRecord) -> logging.LogRecord:
    """*record* with its canonical name, for printing; `record.name`, which filters and other
    handlers read, is left alone."""
    shown = canonical_logger_name(record.name)
    if shown == record.name:
        return record
    clone = _clone(record)
    clone.name = shown
    return clone


class DisplayNameFormatter(logging.Formatter):
    """A `logging.Formatter` whose `%(name)s` is the canonical logger name."""

    def formatMessage(self, record: logging.LogRecord) -> str:
        return super().formatMessage(display_record(record))


# `.session_id` of the conversation the current thread serves; a reused worker thread clears it.
session_context = threading.local()


def set_session_context(session_id: str) -> None:
    session_context.session_id = session_id


def clear_session_context() -> None:
    session_context.session_id = None


def _session_tag() -> str:
    session_id = getattr(session_context, "session_id", None)
    return f" [{session_id}]" if session_id else ""


def _clone(record: logging.LogRecord) -> logging.LogRecord:
    clone = logging.LogRecord.__new__(type(record))
    clone.__dict__.update(record.__dict__)
    return clone


# --- files ---------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class LogFile:
    """A file every logged-for home gets: name, threshold, size rotation, and the logger-name
    prefixes it keeps (empty: every logger)."""

    name: str
    level: int
    max_bytes: int
    backups: int
    prefixes: tuple[str, ...] = ()

    def admits(self, record: logging.LogRecord) -> bool:
        return record.levelno >= self.level and (
            not self.prefixes or canonical_logger_name(record.name).startswith(self.prefixes))


_MODE_FILES: Final = {
    "gateway": LogFile("gateway.log", logging.INFO, 5 * MB, 3, COMPONENT_PREFIXES["gateway"]),
    "gui": LogFile("gui.log", logging.INFO, 10 * MB, 5, COMPONENT_PREFIXES["gui"]),
}


def log_files(mode: str | None = None, *, level: int = logging.INFO, max_bytes: int = 5 * MB,
              backups: int = 3) -> tuple[LogFile, ...]:
    """agent.log (*level*, *max_bytes* x *backups*), errors.log (WARNING, 2 MB x 2), plus
    gateway.log (5 MB x 3) for `mode="gateway"` or gui.log (10 MB x 5) for `mode="gui"`."""
    files = (LogFile("agent.log", level, max_bytes, backups), LogFile("errors.log", logging.WARNING, 2 * MB, 2))
    extra = _MODE_FILES.get(mode or "")
    return files if extra is None else (*files, extra)


# Opens one file of one home; the default is `rotating_file` (concurrent-log-handler on Windows, where a rename
# while another process appends raises WinError 32).
Opener = Callable[[Path, LogFile], logging.FileHandler]


class _Rotating(logging.FileHandler):
    """A file rotated by size as stdlib's RotatingFileHandler rotates it (`name.1` .. `name.N`,
    never an empty or non-regular file), formatting each record once, not twice. A rollover gives
    the new file the old one's owner and mode: a root gateway that rolls a worker's log must not
    lock that worker out. *mode* (a managed install's shared group dir) is set on every file
    opened. A destination failing mid-write is named once on stderr, not a traceback per record."""

    def __init__(self, path: Path, spec: LogFile, mode: int | None) -> None:
        self._mode, self._failing = mode, False
        self.max_bytes, self.backups = (spec.max_bytes if spec.backups > 0 else 0), spec.backups
        super().__init__(path, encoding="utf-8")

    def _open(self) -> Any:
        stream = super()._open()
        if self._mode is not None:
            with contextlib.suppress(OSError):
                os.chmod(self.baseFilename, self._mode)
        return stream

    def emit(self, record: logging.LogRecord) -> None:
        try:
            line = self.format(record) + self.terminator
            stream = self.stream
            if stream is None:
                stream = self.stream = self._open()
            size = stream.tell()
            if 0 < self.max_bytes <= size + len(line) and size and os.path.isfile(self.baseFilename):
                stream = self._roll(stream)
            stream.write(line)
            stream.flush()
        except RecursionError:
            raise
        except Exception:  # health: allow BLE001 -- the logging contract: a handler reports, never raises
            self.handleError(record)
            return
        self._failing = False  # only a write that reached the file ends an outage

    def _roll(self, stream: Any) -> Any:
        base = self.baseFilename
        before = os.stat(base)
        self.stream = None
        stream.close()
        for index in range(self.backups - 1, 0, -1):
            if os.path.exists(f"{base}.{index}"):
                os.replace(f"{base}.{index}", f"{base}.{index + 1}")
        os.replace(base, f"{base}.1")
        stream = self.stream = self._open()
        with contextlib.suppress(OSError):  # a log whose owner cannot be restored still works
            if hasattr(os, "geteuid") and os.geteuid() == 0:
                os.chown(base, before.st_uid, before.st_gid)
            os.chmod(base, before.st_mode & 0o7777 if self._mode is None else self._mode)
        return stream

    def handleError(self, record: logging.LogRecord) -> None:
        error = sys.exc_info()[1]
        if not isinstance(error, OSError) and not (isinstance(error, ValueError) and "closed file" in str(error)):
            super().handleError(record)
            return
        if not self._failing:
            self._failing = True
            _notice(f"hermes_logging: {self.baseFilename} unavailable ({error}); "
                    "file logging paused until it recovers")
        if self.stream is not None:
            with contextlib.suppress(OSError, ValueError):
                self.stream.close()
        self.stream = None


def rotating_file(path: Path, spec: LogFile, *, mode: int | None = None) -> logging.FileHandler:
    """The default `Opener`: *path* rotated by size per *spec*; *mode* is set on every file it opens. On
    Windows, concurrent-log-handler's rotation (no POSIX modes there)."""
    if sys.platform == "win32":
        return ConcurrentRotatingFileHandler(str(path), maxBytes=spec.max_bytes if spec.backups > 0 else 0,
                                             backupCount=spec.backups, encoding="utf-8")
    return _Rotating(path, spec, mode)


class _File:
    """One log file of one home, used only on the listener thread."""

    __slots__ = ("formatter", "handler", "ident", "opener", "path", "spec")

    def __init__(self, path: Path, spec: LogFile, opener: Opener, formatter: logging.Formatter) -> None:
        self.path, self.spec, self.opener, self.formatter = path, spec, opener, formatter
        self.handler: logging.FileHandler | None = None
        self.ident: tuple[int, int] | None = None  # (st_dev, st_ino) of the file being written

    def write(self, record: logging.LogRecord) -> bool:
        """Hand *record* to the file's handler. False when the file cannot be opened."""
        if self.handler is not None and self._replaced():
            self.close()
        handler = self.open()
        if handler is None:
            return False
        stream = handler.stream
        handler.handle(record)
        if handler.stream is not stream:  # the handler rolled over or reopened
            self.ident = _ident(handler.stream)
        return True

    def open(self) -> logging.FileHandler | None:
        """The open handler, opening it if needed; None when the file cannot be opened."""
        if self.handler is None:
            try:
                self.handler = self.opener(self.path, self.spec)
            except OSError:
                return None
            self.handler.setFormatter(self.formatter)
            self.ident = _ident(self.handler.stream)
        return self.handler

    def _replaced(self) -> bool:
        """The path no longer names the file being written: logrotate, `mv` or an rmtree got to it."""
        try:
            st = os.stat(self.path)
        except FileNotFoundError:
            return True
        except OSError:
            return False
        return self.ident is not None and (st.st_dev, st.st_ino) != self.ident

    def close(self) -> bool:
        handler, self.handler, self.ident = self.handler, None, None
        if handler is None:
            return False
        with contextlib.suppress(OSError, ValueError):  # a failed destination's last flush
            handler.close()
        return True


def _ident(stream: Any) -> tuple[int, int] | None:
    if stream is None:  # handlers that reopen per write (concurrent-log-handler) hold none
        return None
    try:
        st = os.fstat(stream.fileno())
    except (OSError, ValueError):
        return None
    return st.st_dev, st.st_ino


class _Router:
    """Every log file this process writes, by home key. Owned by the listener thread."""

    def __init__(self, process: Home, files: Sequence[LogFile], formatter: logging.Formatter,
                 opener: Opener) -> None:
        self.process, self.files, self.formatter, self.opener = process, tuple(files), formatter, opener
        self.open: dict[str, dict[str, _File]] = {}
        self.released: set[str] = set()
        self.failing: set[str] = set()  # process-home files already reported unwritable

    def live(self, home: Home) -> bool:
        """Whether *home* may hold logs. The process home must exist and, when it is a named
        profile, carry no tombstone (it was started for that directory, identity files or not);
        another named profile must be live (identity, no tombstone); another root must hold a
        Hermes identity."""
        if home.key == self.process.key:
            return home.path.is_dir() and (home.profile.is_default or home.store.tomb(home.profile) is Tomb.NONE)
        if not home.profile.is_default:
            return home.store.state(home.profile) is ProfileState.LIVE
        return has_identity(home.path)

    def make_logs(self, home: Home) -> bool:
        """`<home>/logs` exists after this when *home* is live. Only the leaf is made, so a home
        removed after the check is never brought back."""
        if not self.live(home):
            return False
        try:
            os.mkdir(home.path / LOGS_DIR)
        except FileExistsError:
            return True
        except OSError:
            return False
        return True

    def file(self, home: Home, spec: LogFile) -> _File:
        files = self.open.setdefault(home.key, {})
        file = files.get(spec.name)
        if file is None:
            file = files[spec.name] = _File(home.path / LOGS_DIR / spec.name, spec, self.opener, self.formatter)
        return file

    def write_to(self, home: Home, record: logging.LogRecord, specs: Sequence[LogFile]) -> list[LogFile]:
        """Write *record* to *home*'s files for *specs*; return the specs whose file would not open."""
        missed = [spec for spec in specs if not self.file(home, spec).write(record)]
        if missed and self.make_logs(home):  # logs/ was removed from a live home
            missed = [spec for spec in missed if not self.file(home, spec).write(record)]
        return missed

    def write(self, record: logging.LogRecord) -> None:
        specs = [spec for spec in self.files if spec.admits(record)]
        home = getattr(record, "hermes_home", None)
        if specs and home is not None and home.key != self.process.key and home.key not in self.released:
            specs = self._write_routed(home, record, specs)
        if not specs:
            return
        missed = self.write_to(self.process, record, specs)
        for spec in missed:
            if spec.name not in self.failing:
                self.failing.add(spec.name)
                _notice(f"hermes_logging: cannot open {self.process.path / LOGS_DIR / spec.name}; "
                        "its records are dropped until it can be opened")
        self.failing.difference_update(spec.name for spec in specs if spec not in missed)

    def _write_routed(self, home: Home, record: logging.LogRecord, specs: list[LogFile]) -> list[LogFile]:
        if home.key in self.open:
            if not home.profile.is_default and os.path.lexists(home.store.tombstone_path(home.profile)):
                self.close(home)  # a delete has begun: write nothing more into this home
                return specs
        elif not self.make_logs(home):
            return specs
        with bind(home):  # a formatter that depends on the home (its redaction policy) sees this one
            missed = self.write_to(home, record, specs)
        if missed and not self.live(home):
            self.close(home)
        return missed

    def adopt(self, home: Home, files: Sequence[LogFile], *, eager: bool = True) -> None:
        """Add the files of *files* not yet written, undo a release of *home* and open its files (not *eager*:
        `logs/` and each file are made by the first record that goes there)."""
        names = {spec.name for spec in self.files}
        self.files += tuple(spec for spec in files if spec.name not in names)
        self.released.discard(home.key)
        if not eager:
            if home.key == self.process.key and not self.live(home):
                raise FileNotFoundError(f"Hermes home does not exist: {home.path}")
            return
        if home.key == self.process.key and home.profile.is_default:
            os.makedirs(home.path / LOGS_DIR, exist_ok=True)
        elif not self.make_logs(home):
            if home.key == self.process.key:
                raise FileNotFoundError(f"Named profile home does not exist: {home.path}. "
                                        "Create the profile explicitly before using it.")
            return
        for spec in self.files:
            self.file(home, spec).open()

    def release(self, home: Home) -> int:
        if home.key != self.process.key:  # the process home is the fallback: it reopens on demand
            self.released.add(home.key)
        return self.close(home)

    def close(self, home: Home) -> int:
        return sum(file.close() for file in self.open.pop(home.key, {}).values())

    def close_all(self) -> None:
        for files in self.open.values():
            for file in files.values():
                file.close()
        self.open.clear()


def _notice(text: str) -> None:
    with contextlib.suppress(OSError, ValueError):
        print(text, file=safe_stderr())


# --- the queue and its listener ------------------------------------------------------------


class _Call:
    """Work run on the listener thread between two records."""

    def __init__(self, fn: Callable[[], Any]) -> None:
        self.fn, self.done, self.result, self.error = fn, threading.Event(), None, None

    def run(self) -> None:
        try:
            self.result = self.fn()
        except BaseException as error:  # health: allow BLE001 -- re-raised in the waiting caller
            self.error = error
        self.done.set()

    def value(self) -> Any:
        if self.error is not None:
            raise self.error
        return self.result


_STOP: Final = object()


def _listen(_stop: Stop, work: queue.SimpleQueue, router: _Router) -> None:
    """The listener's loop: it ends at the `_STOP` item `shutdown` queues after the last record."""
    while (item := work.get()) is not _STOP:
        if type(item) is _Call:
            item.run()
            continue
        try:
            router.write(item)
        except Exception:  # health: allow BLE001 -- one bad record must not end file logging
            with contextlib.suppress(OSError, ValueError):
                traceback.print_exc(file=safe_stderr())


class _Enqueue(logging.Handler):
    """The root handler: stamps the emitting thread's session tag and bound home on a copy of the
    record (other handlers may still format the original) and queues it."""

    def __init__(self, work: queue.SimpleQueue, level: int) -> None:
        super().__init__(level)
        self.work: queue.SimpleQueue | None = work

    def handle(self, record: logging.LogRecord) -> bool:  # no handler lock: the queue is thread-safe
        work = self.work
        if work is None:  # shut down: dropped until the next setup()
            return False
        clone = _clone(record)
        clone.session_tag = _session_tag()
        clone.hermes_home = bound()
        work.put(clone)
        return True

    def emit(self, record: logging.LogRecord) -> None:
        self.handle(record)


@dataclass(slots=True)
class _Installed:
    router: _Router
    work: queue.SimpleQueue
    owner: Background
    listener: Job
    handler: _Enqueue


_installed: _Installed | None = None
_lock = threading.Lock()  # serializes setup, serve, release and shutdown; the listener never takes it


def _on_listener(installed: _Installed, fn: Callable[[], Any], timeout: float | None = None) -> _Call:
    """Run *fn* on the listener thread after every record queued before it (inline on that thread
    or once it has stopped); return when it ran or *timeout* passed."""
    call, listener = _Call(fn), installed.listener
    if listener.here() or listener.done():
        call.run()
        return call
    installed.work.put(call)
    deadline = None if timeout is None else time.monotonic() + timeout
    while not call.done.wait(0.05):
        if listener.done():  # stopped before reaching it: nothing else touches the files now
            call.run()
        elif deadline is not None and time.monotonic() >= deadline:
            break
    return call


def is_set_up(home: Home | None = None) -> bool:
    """Whether logging is set up and, when *home* is given, whether its files are open."""
    installed = _installed
    if installed is None or home is None:
        return installed is not None
    return home.key in installed.router.open and home.key not in installed.router.released


def setup(home: Home, files: Sequence[LogFile], formatter: logging.Formatter, *,
          root_level: int = logging.INFO, opener: Opener = rotating_file, eager: bool = True) -> Path:
    """Log for *home*; return its `logs/` directory. Idempotent.

    The first call makes *home* the process home (whose files take the records of unbound code and
    of homes that cannot hold logs), opens its files and installs the root handler and listener;
    *formatter*, *opener* and *root_level* (the root logger's floor) count from that call only.
    A later call adds the files in *files* not yet written (gateway.log after the CLI's setup) and
    opens *home*'s files, undoing a `release()`. Raises FileNotFoundError when the first home is a
    named profile that is not live (or, not *eager*, any home that is not). Not *eager*: *home*'s `logs/` and
    files are made by the first record written there, so a command that logs nothing leaves no files."""
    global _installed
    line_buffer_stdout()
    with _lock:
        installed = _installed
        if installed is not None:
            router = installed.router
            if not is_set_up(home) or {spec.name for spec in files} - {spec.name for spec in router.files}:
                _on_listener(installed, lambda: router.adopt(home, files, eager=eager)).value()
                installed.handler.setLevel(min(spec.level for spec in router.files))
            return home.path / LOGS_DIR
        router = _Router(home, files, formatter, opener)
        router.adopt(home, (), eager=eager)
        work: queue.SimpleQueue = queue.SimpleQueue()
        owner = Background("hermes-log")
        listener = owner.thread("listener", _listen, work, router)
        root = logging.getLogger()
        for stale in [h for h in root.handlers if isinstance(h, _Enqueue)]:  # left by shutdown()
            root.removeHandler(stale)
        handler = _Enqueue(work, min(spec.level for spec in router.files))
        root.addHandler(handler)
        if root.level == logging.NOTSET or root.level > root_level:
            root.setLevel(root_level)
        quiet_noisy_loggers()
        atexit.register(shutdown)
        _installed = _Installed(router, work, owner, listener, handler)
    return home.path / LOGS_DIR


def serve(homes: Iterable[Home]) -> bool:
    """Send records bound to *homes* to their own files again after a `release()`. False when
    logging is not set up."""
    with _lock:
        if _installed is None:
            return False
        _installed.router.released.difference_update(home.key for home in homes)  # one atomic set update
    return True


def release(home: Home) -> int:
    """Close this process's files under *home* (before it is deleted: an open file blocks rmtree
    on Windows) and send its later records to the process home's files until `setup()` or
    `serve()` names it again. Records queued before the call are written first. Returns the number
    of files closed."""
    with _lock:
        installed = _installed
        return 0 if installed is None else _on_listener(installed, lambda: installed.router.release(home)).value()


def flush(timeout: float | None = None) -> bool:
    """Wait until every record queued before the call is written. False when *timeout* passed
    first: a hard-exit path bounds the wait, as the listener may be stuck on another process's
    rotation lock."""
    installed = _installed
    return installed is None or _on_listener(installed, lambda: None, timeout).done.is_set()


def shutdown() -> None:
    """Write every queued record, close every file and stop the listener (run at exit). Records
    logged afterwards are dropped until the next `setup()`."""
    global _installed
    with _lock:
        installed, _installed = _installed, None
        if installed is None:
            return
        atexit.unregister(shutdown)
        installed.handler.work = None
        installed.work.put(_STOP)
        installed.owner.close(None)
        installed.router.close_all()


# --- console and stdio -----------------------------------------------------------------------


def quiet_noisy_loggers() -> None:
    for name in NOISY_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)


class _VerboseHandler(logging.StreamHandler):
    def handle(self, record: logging.LogRecord) -> Any:
        record.session_tag = _session_tag()
        return super().handle(record)


def verbose(formatter: logging.Formatter) -> None:
    """Print DEBUG and up on stderr through *formatter* (`--verbose`); once per process."""
    root = logging.getLogger()
    if any(isinstance(handler, _VerboseHandler) for handler in root.handlers):
        return
    handler = _VerboseHandler(safe_stderr())
    handler.setLevel(logging.DEBUG)
    handler.setFormatter(formatter)
    root.addHandler(handler)
    if root.level > logging.DEBUG:
        root.setLevel(logging.DEBUG)
    quiet_noisy_loggers()
    logging.getLogger("rex-deploy").setLevel(logging.INFO)  # its INFO lines are the sandbox's status


def safe_stderr() -> Any:
    """`sys.stderr`, wrapped to replace characters its encoding cannot carry instead of raising."""
    stream = sys.stderr
    encoding = getattr(stream, "encoding", None) or "utf-8"
    if encoding.lower().replace("-", "") in ("utf8", "utf8surrogateescape"):
        return stream
    try:
        wrapped = io.TextIOWrapper(stream.buffer, encoding="utf-8", errors="replace", line_buffering=True)
    except (AttributeError, ValueError):  # no binary buffer under it: use it as it is
        return stream
    wrapped.close = lambda: None  # collecting the wrapper must not close stderr
    return wrapped


_line_buffered: Any = None


def line_buffer_stdout() -> None:
    """Line-buffer a piped stdout, once per stream: Python block-buffers it when it is not a TTY,
    so a supervisor reading the pipe would see a headless agent's output in delayed bursts."""
    global _line_buffered
    stream = sys.stdout
    if stream is None or stream is _line_buffered:
        return
    reconfigure = getattr(stream, "reconfigure", None)
    with contextlib.suppress(OSError, ValueError):  # closed or detached: not worth a crash
        if reconfigure is not None and getattr(stream, "line_buffering", False) is not True and not stream.isatty():
            reconfigure(line_buffering=True)
    _line_buffered = stream


class _RedactingStream:
    """A text stream that redacts each write: a detached process's stdout and stderr are a
    persisted log, and `print` passes no formatter."""

    def __init__(self, stream: Any, redact: Callable[[str], str]) -> None:
        self._stream, self._redact = stream, redact

    def write(self, text: Any) -> Any:
        return self._stream.write(self._redact(text) if isinstance(text, str) else text)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._stream, name)


def redact_stdio(redact: Callable[[str], str]) -> None:
    """Pass every write to stdout and stderr through *redact* (idempotent)."""
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name)
        if stream is not None and not isinstance(stream, _RedactingStream):
            setattr(sys, name, _RedactingStream(stream, redact))
