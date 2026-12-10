"""Process identity: a pid plus the instant the process started.

pm's own copy of what `hermes.core.proc` does, because pm runs before Hermes's environment
exists and imports nothing from `hermes`. A `ProcessId` names one incarnation: a reused pid has a
different start, so two ids are the same process only when both parts match. Nothing in pm uses
an id to decide whether a lock holder is alive (the kernel lock decides); ids identify holders in
messages and order incarnations in the restart ledger.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from typing import Any

_TICKS: int = 100  # start instants are kept in 1/100 s


@dataclass(frozen=True, slots=True, order=True)
class ProcessId:
    pid: int
    start: int | None  # 1/100 s since the epoch (Windows, macOS) or since boot (Linux, with boot)
    boot: str | None = None  # Linux boot id: ticks since boot compare only within one boot

    @classmethod
    def current(cls) -> ProcessId:
        found = cls.read(os.getpid())
        return found if found is not None else cls(os.getpid(), None)

    @classmethod
    def read(cls, pid: int) -> ProcessId | None:
        """The live process under *pid*, or None when nothing runs there."""
        if pid <= 0:
            return None
        if sys.platform == "linux":
            return _read_linux(pid)
        if sys.platform == "win32":
            return _read_windows(pid)
        if sys.platform == "darwin":
            return _read_darwin(pid)
        return cls(pid, None) if _kill0(pid) else None

    def running(self) -> bool:
        """This incarnation provably still runs: same pid, same start. Missing evidence is no."""
        live = ProcessId.read(self.pid)
        return live is not None and self.start is not None and live == self

    def succeeds(self, other: ProcessId) -> bool:
        """This incarnation started after *other* (comparable only with both starts known)."""
        if self.start is None or other.start is None or self.boot != other.boot:
            return False
        return self.start > other.start

    def to_json(self) -> dict[str, Any]:
        return {"pid": self.pid, "start": self.start, "boot": self.boot}

    @classmethod
    def parse(cls, value: Any) -> ProcessId:
        if not isinstance(value, dict) or not isinstance(value.get("pid"), int) or isinstance(value["pid"], bool):
            raise ValueError("a process id is an object with an integer pid")
        start, boot = value.get("start"), value.get("boot")
        if start is not None and (not isinstance(start, int) or isinstance(start, bool)):
            raise ValueError("start must be an integer or null")
        if boot is not None and not isinstance(boot, str):
            raise ValueError("boot must be a string or null")
        return cls(value["pid"], start, boot)


def _kill0(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _read_linux(pid: int) -> ProcessId | None:
    try:
        with open("/proc/sys/kernel/random/boot_id", encoding="ascii") as handle:
            boot = handle.read().strip() or None
        with open(f"/proc/{pid}/stat", "rb") as handle:
            fields = handle.read().rsplit(b")", 1)[1].split()
    except OSError:
        return ProcessId(pid, None) if _kill0(pid) else None
    if fields[0] in (b"Z", b"X"):
        return None
    ticks = int(fields[19]) * _TICKS // os.sysconf("SC_CLK_TCK")
    return ProcessId(pid, ticks, boot)


def _read_darwin(pid: int) -> ProcessId | None:
    import ctypes
    import struct

    buffer = ctypes.create_string_buffer(648)  # struct kinfo_proc, 64-bit
    size = ctypes.c_size_t(len(buffer))
    mib = (ctypes.c_int * 4)(1, 14, 1, pid)  # CTL_KERN, KERN_PROC, KERN_PROC_PID
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.sysctl(mib, 4, buffer, ctypes.byref(size), None, 0) != 0:
        return ProcessId(pid, None) if _kill0(pid) else None
    if size.value == 0 or buffer.raw[36] == 5:  # no such process, or a zombie
        return None
    seconds, micros = struct.unpack_from("=qi", buffer.raw, 0)
    return ProcessId(pid, seconds * _TICKS + micros // 10_000)


def _read_windows(pid: int) -> ProcessId | None:
    assert sys.platform == "win32"
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ProcessId(pid, None) if ctypes.get_last_error() != 87 else None
    try:
        code = wintypes.DWORD()
        if kernel32.GetExitCodeProcess(handle, ctypes.byref(code)) and code.value != 259:  # STILL_ACTIVE
            return None
        times = [wintypes.FILETIME() for _ in range(4)]
        if not kernel32.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)):
            return ProcessId(pid, None)
        filetime = times[0].dwHighDateTime << 32 | times[0].dwLowDateTime  # 100 ns since 1601
        return ProcessId(pid, (filetime - 116_444_736_000_000_000) // 100_000)
    finally:
        kernel32.CloseHandle(handle)
