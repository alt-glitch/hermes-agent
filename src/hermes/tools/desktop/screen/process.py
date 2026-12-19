"""Bounded request/reply pipe to a private X server worker. No network listener."""

import os
import secrets
import selectors
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from hermes.tools.desktop.screen.worker import seat_environment, worker_environment


class DisplayError(RuntimeError):
    """A recoverable Screen startup, ownership or transport error."""


class MissingPackages(DisplayError):
    """This Linux host lacks the Screen's own packages (Xvfb, XTest): `display.install` can add them."""


class Process:
    def __init__(self, width: int, height: int) -> None:
        self.width, self.height = width, height
        self.directory = tempfile.TemporaryDirectory(prefix="hermes-screen-")
        self.root = Path(self.directory.name).resolve()
        # Choose a random high number for this attempt. Only accept it after Xvfb confirms the bind.
        display = f":{10000 + secrets.randbelow(40000)}"
        try:
            self.worker = subprocess.Popen(
                [sys.executable, "-I", str(Path(__file__).with_name("worker.py")), f"{width}x{height}", display],
                cwd=self.root, start_new_session=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, env=worker_environment(self.root, display), bufsize=0)
        except OSError:
            self.directory.cleanup()
            raise
        try:
            if self._reply() != display:
                raise DisplayError("The private display did not start.")
            self.environment = seat_environment(self.root, display)
        except BaseException:
            self.close()
            raise

    def _reply(self) -> str:
        deadline = time.monotonic() + 8
        output = self.worker.stdout
        assert output is not None
        data = bytearray()
        with selectors.DefaultSelector() as selector:
            selector.register(output, selectors.EVENT_READ)
            while not data.endswith(b"\n"):
                left = deadline - time.monotonic()
                if left <= 0 or not selector.select(left):
                    raise DisplayError("The private display timed out. Restart Screen.")
                chunk = os.read(output.fileno(), 65536)
                if not chunk or len(data) + len(chunk) > 8 * 1024 * 1024:
                    raise DisplayError("The private display stopped. Check Xvfb, XTest and Pillow XCB support.")
                data.extend(chunk)
        return data[:-1].decode("ascii")

    def send(self, command: str) -> str:
        stream = self.worker.stdin
        assert stream is not None
        payload = (command + "\n").encode("ascii")
        # The display lock allows only one outstanding command. A large paste
        # needs more than one pipe write; never let a stalled worker block a lease.
        if len(payload) <= 4096:
            if stream.write(payload) != len(payload):
                raise DisplayError("Screen input was not accepted.")
        else:
            self._write_large(stream.fileno(), payload)
        return self._reply()

    @staticmethod
    def _write_large(fd: int, payload: bytes) -> None:
        deadline = time.monotonic() + 8
        pending = memoryview(payload)
        os.set_blocking(fd, False)
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(fd, selectors.EVENT_WRITE)
                while pending:
                    left = deadline - time.monotonic()
                    if left <= 0 or not selector.select(left):
                        raise DisplayError("The private display stopped accepting input.")
                    pending = pending[os.write(fd, pending):]
        finally:
            os.set_blocking(fd, True)

    def close(self) -> None:
        if self.worker.stdin:
            self.worker.stdin.close()
        if self.worker.stdout:
            self.worker.stdout.close()
        try:
            self.worker.wait(timeout=5)
        except subprocess.TimeoutExpired:
            # Only the worker and its own private X server belong to this process group.
            os.killpg(self.worker.pid, signal.SIGKILL)
            self.worker.wait()
        finally:
            self.directory.cleanup()
