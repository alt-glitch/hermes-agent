"""Standard streams fit for the CLI's output, set up before a new command prints anything.

The CLI prints box-drawing characters and the ☤ glyph; under a non-UTF-8 stream encoding that
raises before the command starts (a fresh Raspberry Pi, a Windows console on cp1252). Children
inherit the fix through `PYTHONUTF8`/`PYTHONIOENCODING`, never overriding a user's own setting.
"""

from __future__ import annotations

import os
import sys

_ENABLE_VIRTUAL_TERMINAL_PROCESSING = 0x0004


def prepare() -> None:
    repaired = _utf8_streams(("stdout", "stderr"))
    if sys.platform == "win32":
        _utf8_streams(("stdin",))
        _enable_windows_vt()
        repaired = True  # child Pythons on Windows default to the console code page
    if repaired:
        os.environ.setdefault("PYTHONUTF8", "1")
        os.environ.setdefault("PYTHONIOENCODING", "utf-8")


def _utf8_streams(names: tuple[str, ...]) -> bool:
    repaired = False
    for name in names:
        stream = getattr(sys, name, None)
        encoding = (getattr(stream, "encoding", "") or "").lower().replace("-", "")
        reconfigure = getattr(stream, "reconfigure", None)
        if encoding == "utf8" or reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (OSError, ValueError):  # a closed stream keeps its encoding
            continue
        repaired = True
    return repaired


def _enable_windows_vt() -> None:
    """Let a conhost console interpret the ANSI colours the CLI prints; a console that refuses gets
    NO_COLOR, so it shows plain text instead of escape garbage."""
    import ctypes
    import msvcrt
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # ty: ignore[missing-attribute]
    for stream in (sys.stdout, sys.stderr):
        try:
            handle = msvcrt.get_osfhandle(stream.fileno())  # ty: ignore[missing-attribute]
        except (AttributeError, OSError, ValueError):
            continue
        mode = wintypes.DWORD()
        if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            continue
        wanted = mode.value | _ENABLE_VIRTUAL_TERMINAL_PROCESSING
        if wanted != mode.value and not kernel32.SetConsoleMode(handle, wanted):
            os.environ.setdefault("NO_COLOR", "1")
