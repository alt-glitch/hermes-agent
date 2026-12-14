"""The local session kernel: one Python child per conversation (and interpreter, directory, mode and
tool set), started through the exec spawn primitive, one cell per execute_code call.

The host side runs in the calling thread: it sends the cell, then reads the child's stdout and
stderr through one selector, hands each tool call frame to `dispatch` as it arrives (which answers
it inline, or later from a worker thread in code mode), and returns when the cell's `done` frame
lands, the child exits, the deadline passes or the turn is cancelled, whatever calls are running.
A timeout or cancel kills the whole tree: a cell cannot be stopped in place safely."""

import contextlib
import json
import os
import secrets
import selectors
import shutil
import tempfile
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, Protocol

from hermes.core.json import JsonObject, NotJson, parse_object
from hermes.core.units import Seconds, seconds
from hermes.tools.exec import spawn
from hermes.tools.exec.code import runner

_STDERR_CAP = 10_000
_RAW_CAP = 5_000_000


class Dispatch(Protocol):
    """Answers a cell's tool call through *reply*: inline (main's execute_code) or later from another thread."""

    def submit(self, tool: str, args: object, reply: Callable[[str], None]) -> None: ...

    def waited(self) -> float:
        """Seconds the calls have spent waiting on a person: not counted against the cell's deadline."""
        ...

    def expired(self) -> None:
        """The cell's deadline passed (told before the kernel is killed): no call it made may start or ask now."""
        ...


@dataclass(frozen=True, slots=True)
class Spec:
    """What one kernel is for: a different value needs a different child."""

    python: str
    cwd: str                           # "" = the kernel's own staging directory (strict mode)
    mode: str
    tools: frozenset[str]
    functions: str | None = None       # code mode: the generated tool functions (`runner.program_module`)


@dataclass(slots=True)
class Settled:
    """How a cell ended, before the tool's result is assembled."""

    status: Literal["success", "timeout", "interrupted", "error"]
    payload: JsonObject = field(default_factory=dict)
    raw: str = ""                      # what the cell's subprocesses wrote to fd 1
    stderr: str = ""                   # what reached fd 2 outside the cell's capture


class Kernel:
    def __init__(self, spec: Spec, environ: Mapping[str, str], scratch: str | None) -> None:
        self.spec = spec
        self.staging = tempfile.mkdtemp(prefix="hermes_kernel_", dir=scratch)
        self.sentinel = ("@@HERMES-KERNEL-" + secrets.token_urlsafe(16) + "@@").encode()
        library = runner.tools_module(spec.tools, "kernel") if spec.functions is None else \
            runner.program_module(spec.functions, "kernel")
        Path(self.staging, "hermes_tools.py").write_text(library, encoding="utf-8")
        Path(self.staging, "hermes_kernel.py").write_text(runner.KERNEL, encoding="utf-8")
        env = {**environ, "HERMES_KERNEL_SENTINEL": self.sentinel.decode(),
               "PYTHONPATH": os.pathsep.join(p for p in (self.staging, environ.get("PYTHONPATH", "")) if p)}
        self.child = spawn.spawn([spec.python, os.path.join(self.staging, "hermes_kernel.py")],
                                  cwd=spec.cwd or self.staging, env=env, stdin=spawn.Stdin.PIPE, merge=False)
        self.count = 0
        self._out = bytearray()        # unparsed stdout: raw output and frames
        self._writing = threading.Lock()  # replies may come from the calls' worker threads

    @property
    def alive(self) -> bool:
        return self.child.poll() is None

    def close(self) -> None:
        self.child.kill()
        self.child.close()
        shutil.rmtree(self.staging, ignore_errors=True)

    def _send(self, message: Mapping[str, object]) -> None:
        data = (json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8", "surrogatepass")
        sent = 0
        with self._writing:
            while sent < len(data):
                try:
                    sent += self.child.write(data[sent:])
                except BlockingIOError:
                    time.sleep(0.005)

    def drain(self) -> None:
        """Discard what arrived between cells; a late tool call there gets a refusal."""
        while (chunk := spawn.read_some(self.child.fd)) and chunk:
            self._out += chunk
        raw: list[bytes] = []
        for frame in self._frames(raw):
            if frame.get("t") == "call":
                self._reply(frame, json.dumps({"error": "No active execute_code cell: the cell this kernel call "
                                                        "belonged to has settled, so its tool authority is retired."}))
        if self.child.err_fd is not None:
            while (chunk := spawn.read_some(self.child.err_fd)) and chunk:
                pass

    def _reply(self, frame: Mapping[str, object], result: str) -> None:
        with contextlib.suppress(OSError):  # the child is gone: its own read sees the end
            self._send({"t": "reply", "id": frame.get("id"), "result": result})

    def _frames(self, raw: list[bytes]) -> list[JsonObject]:
        """Split the stdout buffer into complete frames; bytes outside frames go to *raw*."""
        marker = b"\n" + self.sentinel + b" "
        frames: list[JsonObject] = []
        while True:
            at = self._out.find(marker)
            if at < 0:
                keep = len(marker)
                if len(self._out) > keep:
                    raw.append(bytes(self._out[:-keep]))
                    del self._out[:-keep]
                return frames
            raw.append(bytes(self._out[:at]))
            head_end = self._out.find(b"\n", at + len(marker))
            if head_end < 0:
                del self._out[:at]
                return frames
            length = self._out[at + len(marker):head_end]
            if not length.isdigit():
                raw.append(bytes(self._out[at:at + len(marker)]))
                del self._out[:at + len(marker)]
                continue
            end = head_end + 1 + int(length)
            if len(self._out) < end:
                del self._out[:at]
                return frames
            try:
                frames.append(parse_object(bytes(self._out[head_end + 1:end]).decode("utf-8", "replace")))
            except NotJson:
                frames.append({"t": "done", "status": "protocol-error"})
            del self._out[:end]

    def run(self, code: str, *, timeout: Seconds, cancelled: Callable[[], bool],
            dispatch: Dispatch, skill_env: Mapping[str, str]) -> Settled:
        self.drain()
        self.count += 1
        self._send({"t": "cell", "n": self.count, "code": code, "skill_env": skill_env})
        return self._await(seconds(time.monotonic() + timeout) if timeout else None, cancelled, dispatch)

    def _await(self, deadline: Seconds | None, cancelled: Callable[[], bool], dispatch: Dispatch) -> Settled:
        raw: list[bytes] = []
        stderr = bytearray()
        sel = selectors.DefaultSelector()
        sel.register(self.child.fd, selectors.EVENT_READ)
        if self.child.err_fd is not None:
            sel.register(self.child.err_fd, selectors.EVENT_READ)
        try:
            while True:
                if cancelled():
                    return Settled("interrupted", raw=_text(raw), stderr=stderr.decode("utf-8", "replace"))
                if deadline is not None and time.monotonic() - dispatch.waited() > deadline:
                    dispatch.expired()
                    return Settled("timeout", raw=_text(raw), stderr=stderr.decode("utf-8", "replace"))
                if not sel.get_map():
                    return Settled("error", raw=_text(raw), stderr=stderr.decode("utf-8", "replace"))
                for key, _ in sel.select(0.05):
                    chunk = spawn.read_some(key.fd)
                    if chunk is None:
                        sel.unregister(key.fd)
                    elif key.fd == self.child.fd:
                        self._out += chunk
                    elif len(stderr) < _STDERR_CAP:
                        stderr += chunk[:_STDERR_CAP - len(stderr)]
                for frame in self._frames(raw):
                    if frame.get("t") == "call":
                        dispatch.submit(str(frame.get("tool", "")), frame.get("args", {}),
                                        lambda result, frame=frame: self._reply(frame, result))
                    elif frame.get("status") == "protocol-error":
                        return Settled("error", raw=_text(raw), stderr=stderr.decode("utf-8", "replace"))
                    else:
                        return Settled("success", frame, _text(raw), stderr.decode("utf-8", "replace"))
        finally:
            sel.close()


def _text(chunks: list[bytes]) -> str:
    data = b"".join(chunks)
    return data[:_RAW_CAP].decode("utf-8", "replace")
