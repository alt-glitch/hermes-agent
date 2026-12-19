"""A gateway that wedges before its event loop runs is restarted, not left hanging (`main`'s
`hermes_startup_watchdog.py`, OOF-298).

Every other liveness signal (the systemd watchdog beat, the status file) assumes start-up finished. A process that
deadlocks before its loop is alive (`main` saw ~30 hours with every thread parked, no logs, a live PID) would never
be revived. A thread armed at entry and disarmed once the loop runs writes every thread's stack to
`<home>/logs/gateway-startup-watchdog.log` with one JSON line saying why, then exits with the restart code, so the
service manager starts the gateway again.

A slow start that is still working is not killed: when the deadline passes, a process that spent at least a
second of CPU in the last window gets the window again, at most three times. Settings are environment-only
(`HERMES_STARTUP_WATCHDOG=0` turns it off, `HERMES_STARTUP_WATCHDOG_TIMEOUT_S` sets the window, 30 s at least, 300
s by default) because reading config.yaml is itself part of what it watches. Standard library only: arming
precedes importing the gateway, and an import-time deadlock is in scope.
"""

import contextlib
import datetime
import faulthandler
import json
import os
import threading
import time
from collections.abc import Mapping
from pathlib import Path

DEFAULT_TIMEOUT = 300.0
MIN_TIMEOUT = 30.0
RESTART_EXIT = 75             # the service-restart code (`serve.EXIT_RESTART`), restated: no gateway import here
DUMP = ("logs", "gateway-startup-watchdog.log")
_CPU_PROGRESS = 1.0           # CPU seconds within one window that count as a start still working
_MAX_EXTENSIONS = 3           # so the runway is at most four windows
_EXIT_BOUND = 10.0            # the whole fire path; past it the process exits regardless
_OFF = frozenset({"0", "false", "no", "off"})


def timeout_of(environ: Mapping[str, str]) -> float | None:
    """The window in seconds; None when the watchdog is turned off. Garbage reads as the default."""
    if environ.get("HERMES_STARTUP_WATCHDOG", "").strip().lower() in _OFF:
        return None
    raw = environ.get("HERMES_STARTUP_WATCHDOG_TIMEOUT_S", "").strip()
    try:
        value = float(raw) if raw else DEFAULT_TIMEOUT
    except ValueError:
        return DEFAULT_TIMEOUT
    return DEFAULT_TIMEOUT if value <= 0 else max(value, MIN_TIMEOUT)


class StartupWatchdog:
    """One gateway start's watchdog: `arm` at entry, `disarm` once the loop runs. A disarm and a fire never both
    win: the first to take the lock decides."""

    def __init__(self, home: Path, timeout: float) -> None:
        self.home, self.timeout = home, timeout
        self._lock = threading.Lock()
        self._settled = threading.Event()
        self._fired = False
        self._thread = threading.Thread(target=self._watch, name="gateway-startup-watchdog", daemon=True)

    @classmethod
    def arm(cls, home: Path, environ: Mapping[str, str]) -> StartupWatchdog | None:
        timeout = timeout_of(environ)
        if timeout is None:
            return None
        watchdog = cls(home, timeout)
        watchdog._thread.start()
        return watchdog

    def disarm(self) -> None:
        """Start-up reached a live loop (or ended before one). Idempotent; the thread is gone when this returns,
        unless it is already firing."""
        with self._lock:
            if self._fired:
                return
            self._settled.set()
        if self._thread.is_alive() and threading.current_thread() is not self._thread:
            self._thread.join()

    def _watch(self) -> None:
        extensions, cpu = 0, time.process_time()
        while not self._settled.wait(self.timeout):
            spent, cpu = time.process_time() - cpu, time.process_time()
            if spent >= _CPU_PROGRESS and extensions < _MAX_EXTENSIONS:
                extensions += 1
                continue
            with self._lock:
                if self._settled.is_set():
                    return
                self._fired = True
            self._fire(extensions)
            return

    def _fire(self, extensions: int) -> None:
        escort = threading.Timer(_EXIT_BOUND, os._exit, (RESTART_EXIT,))   # forensics must not keep it alive
        escort.daemon = True
        escort.start()
        waited = self.timeout * (1 + extensions)
        record = {"event": "gateway_startup_watchdog", "at": datetime.datetime.now(datetime.UTC).isoformat(),
                  "pid": os.getpid(), "waited_s": waited, "cpu_extensions": extensions, "exit_code": RESTART_EXIT}
        try:
            path = self.home.joinpath(*DUMP)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as dump:
                dump.write(json.dumps(record) + "\n")
                dump.flush()
                faulthandler.dump_traceback(dump, all_threads=True)
        except OSError:
            pass   # the exit matters more than the record
        with contextlib.suppress(OSError):
            os.write(2, (f"Gateway start-up made no progress for {waited:.0f}s: thread stacks written to "
                         f"{self.home.joinpath(*DUMP)}; exiting {RESTART_EXIT} so the service manager restarts it.\n"
                         ).encode())
        os._exit(RESTART_EXIT)
