"""A chat's `/update`: `hermes update --gateway` started so it outlives the gateway it restarts.

`main`'s gateway (slash_commands `_spawn_detached_update`) runs the update in a new session through a
shell that sends its output to `<home>/.update_output.txt` and, whatever happened to the update (a crash
included), writes its exit status to `<home>/.update_exit_code` (temp file, then rename: the watcher reads
an empty file as a failure). The gateway that asked, or the next one after the restart, reads both to tell
the chat how it went; which chat asked is the gateway's own marker. Refuse first with
`hermes.services.install.update_refusal`: only a git checkout is updated here.
"""

import shlex
import subprocess
import sys
import threading
from collections.abc import Mapping
from pathlib import Path

from hermes.services.update.checkout import Tree, clean_environment

OUTPUT = ".update_output.txt"
EXIT_CODE = ".update_exit_code"


def start(root: Path, home: Path, environ: Mapping[str, str]) -> subprocess.Popen[bytes]:
    """Start `hermes update --gateway` for the checkout at `root` and the home `home`, detached; an OSError
    when it could not start (nothing is left behind then). The process is reaped in the background."""
    if sys.platform == "win32":  # main runs an inline Python helper there; not built, no Windows host to run it
        raise OSError("a chat cannot start `hermes update` on Windows in this version; run `hermes update` "
                      "in a terminal")
    launcher, log, code = Tree(root).launcher, home / OUTPUT, home / EXIT_CODE
    code.unlink(missing_ok=True)
    script = (f"{shlex.quote(str(launcher))} update --gateway > {shlex.quote(str(log))} 2>&1; "
              f"rc=$?; printf '%s' \"$rc\" > {shlex.quote(f'{code}.tmp')} && "
              f"mv -f {shlex.quote(f'{code}.tmp')} {shlex.quote(str(code))}")
    environment = {**clean_environment(environ), "HERMES_HOME": str(home), "PYTHONUNBUFFERED": "1"}
    process = subprocess.Popen(["/bin/sh", "-c", script], cwd=root, env=environment, stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    # The gateway outlives most updates: an unreaped child stays a zombie until it restarts.
    threading.Thread(target=process.wait, name=f"update-reaper-{process.pid}", daemon=True).start()
    return process


def finished(home: Path) -> int | None:
    """The exit status of the last chat update in `home`, or None while it runs (or none ran)."""
    try:
        text = (home / EXIT_CODE).read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return int(text) if text.lstrip("-").isdigit() else 1


def output(home: Path) -> str:
    """What the last chat update printed so far ("" before it started)."""
    try:
        return (home / OUTPUT).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
