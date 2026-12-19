"""The user's computer for the device cua-driver differential: each script runs in bash there (its temp dir as the
working directory, the given stdin, the given timeout), and every script, stdin and timeout is recorded. Shared
by `main`'s side (main_cua_device.py, under b.sh) and ours; no Hermes imports."""

import os
import re
import signal
import subprocess
from typing import Any

_TOKENS = ((re.compile(r"hcua-[0-9a-f]{10,32}"), "hcua-X"), (re.compile(r"hermes-cua-shot-[0-9a-f]{12}"), "shot-X"),
           (re.compile(r"__HERMES_FETCH_[0-9a-f]{12}__"), "__FETCH_X__"))


def normalised(text: str) -> str:
    for pattern, name in _TOKENS:
        text = pattern.sub(name, text)
    return text


class Computer:
    def __init__(self, cwd: str, env: dict[str, str]) -> None:
        self.cwd, self.env = cwd, env
        self.scripts: list[list[Any]] = []
        self.groups: list[int] = []

    def run(self, script: str, timeout: float, stdin: str | None) -> tuple[int, str]:
        self.scripts.append([normalised(script), normalised(stdin or ""), timeout])
        proc = subprocess.Popen(["bash", "-c", script], cwd=self.cwd, env=self.env, stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True)
        self.groups.append(proc.pid)
        out, _ = proc.communicate(stdin or "", timeout=timeout)
        return proc.returncode, out

    def end(self) -> None:
        """Whatever a script left running there (the daemon's watchdog, a daemon) ends with the test."""
        for group in self.groups:
            try:
                os.killpg(group, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                continue
