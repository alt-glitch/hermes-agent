"""`hermes update --desktop-handoff`: the desktop app of a source install hands its update over and quits.

The app starts this detached and exits; the update waits for that process to be gone (its files and the
gateway it may host are then free), runs, and starts the app again whatever the outcome, so the user
is never left without the window they closed to update.
"""

import os
import subprocess
import time

from hermes.services.update.checkout import Say, clean_environment
from hermes.services.update.run import Run, update

WAIT_SECONDS = 600


def hand_off(
    run: Run,
    pid: int | None,
    relaunch: str | None,
    relaunch_args: tuple[str, ...],
    say: Say,
    *,
    wait: float = WAIT_SECONDS,
) -> int:
    """Wait up to `wait` seconds for the app's process `pid` to be gone, update, start `relaunch` again."""
    if pid is not None and not _gone(pid, wait):
        say(f"✗ The desktop app (process {pid}) did not exit within {wait:.0f} seconds; nothing was updated.")
        code = 1
    else:
        code = update(run, say)
    if relaunch:
        try:
            subprocess.Popen(
                [relaunch, *relaunch_args],
                env=clean_environment(run.environ),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError as error:
            say(f"⚠ Could not start the desktop app again ({relaunch}): {error}")
    return code


def _gone(pid: int, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while True:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        except PermissionError:
            pass  # alive under another user
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.25)
