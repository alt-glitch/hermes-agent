"""Whether a recorded pid is still the bot that was started: a pid the OS reused is never signalled.

`main` asked Hermes' gateway module (`gateway.status._pid_exists`, `get_process_start_time`); the same answers
here, read the same way, so a `.active.json` the previous Hermes wrote still matches its running bot.
"""

import contextlib
import os
from pathlib import Path


def pid_alive(pid: int) -> bool:
    """Alive and not a zombie (a zombie cannot be stopped and is not running)."""
    if not pid:
        return False
    try:
        import psutil
    except ImportError:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        return True
    with contextlib.suppress(Exception):
        if psutil.Process(pid).status() == psutil.STATUS_ZOMBIE:
            return False
    return bool(psutil.pid_exists(pid))


def start_time(pid: int) -> int | None:
    """Field 22 of `/proc/<pid>/stat` (clock ticks since boot) on Linux; elsewhere psutil's creation time in
    centiseconds; None when neither can be read. Only compared with a value read the same way on this host."""
    try:
        # Field 22 counted after comm's last ")": comm may hold spaces or non-UTF-8 bytes.
        return int(Path(f"/proc/{int(pid)}/stat").read_bytes().rsplit(b")", 1)[1].split()[19])
    except (IndexError, ValueError, OSError):
        pass
    try:
        import psutil

        return round(psutil.Process(pid).create_time() * 100)
    except Exception:
        return None


def argv(pid: int) -> list[str] | None:
    try:
        import psutil

        return psutil.Process(pid).cmdline()
    except Exception:
        return None
