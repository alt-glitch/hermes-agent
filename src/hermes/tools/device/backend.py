"""The `device` backend: bash on the user's own computer, through the Hermes Desktop app.

Only a `device="user"` tool call reaches one (`hermes.tools.device.dispatch`); `terminal.backend` never names it.
There is no local process: `run` sends one `device.exec` request to the connection that declared the device and the
app runs the script with that computer's POSIX shell (bash; Git Bash on Windows), so the terminal's snapshot and cwd
tracking, the remote file peer and `FileJob` background processes work there unchanged. Each exec carries the grant
the app minted for the current tool call (bound to the calling thread by `calling`), or the route's standing grant
for a background process's polls; the app refuses anything else. `main`'s `terminal_backends/device.py`.

Nothing of this host's environment rides an exec: no secrets, no skill grants, no sudo password (4d8de9a8a5).
"""

import contextlib
import threading
import time
import uuid
from collections.abc import Callable, Generator
from functools import partial

from hermes.core.json import JsonObject
from hermes.core.units import seconds
from hermes.tools.device.route import (
    NOT_RUN_EXIT,
    NOT_RUN_PREFIX,
    CallGrant,
    DeviceRequestError,
    DeviceRoute,
    renew_standing_grant,
)
from hermes.tools.exec.backends.contract import Capabilities, FileJobs
from hermes.tools.exec.spawn import Finished

CAPS = Capabilities(isolated=True, host_files=False, pty=False, stdin=False)
_EXEC_GRACE_S = 30
_ANSWER_GRACE_S = 2
_CANCEL_TIMEOUT_S = seconds(10)
_MAX_TIMEOUT_S = 86_400
_TIMEOUT_EXIT = 124


def _not_run(why: str = "") -> Finished:
    return Finished(f"{NOT_RUN_PREFIX}{': ' + why if why else ''}]".encode(), b"", NOT_RUN_EXIT)


def _stopped_or_late(stop: Callable[[], bool], late: float) -> bool:
    return stop() or time.monotonic() >= late


def not_run(output: str) -> bool:
    """True when a result's output is the app's refusal (or no answer), not a command's own output."""
    return output.lstrip().startswith(NOT_RUN_PREFIX)


class DeviceBackend(FileJobs):
    name = "device"
    caps = CAPS

    def __init__(self, route: DeviceRoute) -> None:
        self.route = route
        device = route.device
        self.scratch = device.temp_dir or "/tmp"
        self.home = "~"  # the device shell expands it; commands start in the declared `cwd`
        self._lock = threading.Lock()
        self._calls: dict[int, CallGrant] = {}

    @contextlib.contextmanager
    def calling(self, call: CallGrant) -> Generator[None]:
        """Execs made on this thread inside the block carry *call*'s grant."""
        ident = threading.get_ident()
        with self._lock:
            outer = self._calls.get(ident)
            self._calls[ident] = call
        try:
            yield
        finally:
            with self._lock:
                if outer is None:
                    self._calls.pop(ident, None)
                else:
                    self._calls[ident] = outer

    def _call(self) -> CallGrant | None:
        with self._lock:
            return self._calls.get(threading.get_ident())

    def run(self, script: str, *, cwd: str, timeout: float, stop: Callable[[], bool],
            stdin: bytes | None = None) -> Finished:
        route = self.route
        call = self._call()
        held = call.current() if call is not None else None
        # A grant the app forgot (it restarted) is asked for again: by the call itself, or outside any call (a
        # background command's poll) as the route's standing grant. Asked before the command's timer starts.
        renew = call.reauthorize if call is not None and held else partial(renew_standing_grant, route)
        grant = held or route.grants.standing() or renew(stop)
        exec_id = uuid.uuid4().hex
        timeout_s = max(1, min(int(timeout), _MAX_TIMEOUT_S))
        params: JsonObject = {"device_id": route.device.device_id, "exec_id": exec_id, "command": script,
                              "login": False, "timeout_s": timeout_s}
        if stdin is not None:
            params["stdin"] = stdin.decode("utf-8", "replace")
        for last in (False, True):
            if stop():  # checked before anything is sent: a stopped command never starts late
                return _not_run("it was stopped before it started")
            if not grant:
                return _not_run("it has not allowed this action")
            started = time.monotonic()
            # The app ends the command at `timeout_s` and answers; one that has not answered a moment later is
            # stopped from here (`main`'s environment cancels at the command's timeout).
            late = started + timeout_s + _ANSWER_GRACE_S
            try:
                answer = route.request("device.exec", {**params, "grant": grant},
                                       timeout=seconds(timeout_s + _EXEC_GRACE_S),
                                       cancelled=partial(_stopped_or_late, stop, late))
            except DeviceRequestError as exc:
                if exc.code == 0:  # sent and never answered: it may be running there, so it is stopped
                    self._cancel(params)
                if stop():
                    return Finished(b"", b"", 130, interrupted=True)
                if exc.code == 0 and time.monotonic() >= late:
                    return Finished(b"", b"", _TIMEOUT_EXIT, timed_out=True)
                if exc.code == 4403:
                    route.grants.drop(grant)  # the app forgot it (a restart, a setting change): ask once more
                    if not last:
                        grant = renew(stop)
                        continue
                return _not_run(exc.message)
            output = str(answer.get("output") or "")
            if answer.get("truncated"):
                output = "[earlier output was cut by the Hermes Desktop app]\n" + output
            code = answer.get("exit_code")
            code = code if isinstance(code, int) else 1
            timed_out = code == _TIMEOUT_EXIT and time.monotonic() - started >= timeout_s - 0.5
            return Finished(output.encode("utf-8"), b"", code, timed_out=timed_out)
        return _not_run()

    @staticmethod
    def refused(done: Finished) -> bool:
        """*done* is the app's refusal or no answer (the command never ran there), not the command's own result."""
        return done.returncode == NOT_RUN_EXIT and not_run(done.output.decode("utf-8", "replace"))

    def _cancel(self, sent: JsonObject) -> None:
        """Stop the exec *sent* (its `device_id` and `exec_id`) on the user's computer."""
        with contextlib.suppress(DeviceRequestError):  # gone with its connection, or already finished
            self.route.request("device.cancel", {"device_id": sent["device_id"], "exec_id": sent["exec_id"]},
                               timeout=_CANCEL_TIMEOUT_S, cancelled=lambda: False)

    def close(self) -> None:
        """Nothing to stop on this side: the app owns its processes and ends them with the chat."""
