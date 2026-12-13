"""The hooks: track the test and temp files a tool call created, and clean up when the turn ends.

`tool.before` notes which paths named in a `write_file`, `patch` or `terminal` call do not exist yet; `tool.after`
tracks those of them that exist now and the profile's rules call disposable. Only a path the call's own
before-snapshot saw absent is tracked: a file the call edited, ran or listed, or a path another hook swapped in
after the snapshot, never is. A call is known by its session and call id together (a local model server may send
one constant call id). `turn.end` runs the quick cleanup when the turn tracked a test file.

The snapshots and the turn's tracked test files live in this process, one `Tracker` per profile directory (a
gateway serves several profiles from one copy of this module).
"""

import os
import re
import shlex
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from hermes_plugin import Plugin
from hermes_plugin.hooks import ToolAfter, ToolBefore, TurnEnd

from .cleanup import Profile, fmt_size

SNAPSHOT_TTL = 3600.0  # a call whose after-hook never comes (it was blocked) must not keep its snapshot
_DRIVE = re.compile(r"^[A-Za-z]:[\\/]")


def _path_arg(args: Mapping[str, Any]) -> set[str]:
    path = args.get("path")
    return {path} if isinstance(path, str) and path else set()


def _command_paths(args: Mapping[str, Any]) -> set[str]:
    """Absolute or home-relative words of a shell command (`touch /tmp/hermes-x/test_foo.py`); the profile's
    rules filter them later. Windows paths keep their backslashes (non-POSIX splitting keeps quotes, so a
    wrapping pair is taken off)."""
    command = args.get("command")
    if not isinstance(command, str) or not command:
        return set()
    try:
        words = shlex.split(command, posix=os.name == "posix")
    except ValueError:
        return set()
    found = set()
    for word in words:
        if len(word) >= 2 and word[0] == word[-1] and word[0] in "'\"":
            word = word[1:-1]
        if word.startswith(("/", "~")) or _DRIVE.match(word):
            found.add(word)
    return found


PATHS: Mapping[str, Callable[[Mapping[str, Any]], set[str]]] = {
    "write_file": _path_arg, "patch": _path_arg, "terminal": _command_paths}


class Tracker:
    """One profile's before-snapshots and the test files each turn tracked."""

    def __init__(self, profile: Profile) -> None:
        self.profile = profile
        self._lock = threading.Lock()
        self._absent: dict[tuple[str, str], tuple[float, frozenset[str]]] = {}
        self._tests: dict[str, set[str]] = {}

    def before(self, session: str, call: str, paths: set[str]) -> None:
        now = time.monotonic()
        try:
            absent = frozenset(str(p) for p in (Path(raw).expanduser() for raw in paths) if not p.exists())
        except (OSError, RuntimeError, ValueError):
            absent = frozenset()
        with self._lock:
            for key in [k for k, (taken, _) in self._absent.items() if now - taken > SNAPSHOT_TTL]:
                del self._absent[key]
            self._absent[(session, call)] = (now, absent)

    def after(self, session: str, call: str, paths: set[str]) -> None:
        with self._lock:
            absent = self._absent.pop((session, call), (0.0, frozenset()))[1]
        for raw in paths if absent else ():
            try:
                path = Path(raw).expanduser()
                created = str(path) in absent and path.exists()
            except (OSError, RuntimeError, ValueError):
                continue
            category = self.profile.category(path) if created else None
            if category is not None and self.profile.track(str(path), category) and category == "test":
                with self._lock:
                    self._tests.setdefault(session, set()).add(str(path))

    def turn_ended(self) -> bool:
        """Whether any turn tracked a test file since the last end (a subagent's turn counts for its parent's)."""
        with self._lock:
            had = bool(self._tests)
            self._tests.clear()
        return had


_trackers: dict[Path, Tracker] = {}
_trackers_lock = threading.Lock()


def tracker(plugin: Plugin) -> Tracker:
    with _trackers_lock:
        found = _trackers.get(plugin.home)
        if found is None:
            found = _trackers[plugin.home] = Tracker(Profile(plugin.home))
        return found


def before(event: ToolBefore, plugin: Plugin) -> None:
    """Never raises: a failing `tool.before` hook blocks the call."""
    extract = PATHS.get(event.name)
    if extract is None or not event.call_id:
        return
    try:
        tracker(plugin).before(event.session_id, event.call_id, extract(event.args))
    except Exception as error:  # a failing tool.before hook blocks the call: this one must never fail
        plugin.log.debug("disk-cleanup: snapshot failed: %s", error)


def after(event: ToolAfter, plugin: Plugin) -> None:
    extract = PATHS.get(event.name)
    if extract is None or not event.call_id:
        return
    tracker(plugin).after(event.session_id, event.call_id, extract(event.args))


def turn_end(event: TurnEnd, plugin: Plugin) -> None:
    found = tracker(plugin)
    if not found.turn_ended():
        return
    summary = found.profile.quick()
    if summary["deleted"] or summary["empty_dirs"]:
        found.profile.log(f"AUTO_QUICK (session_end): deleted={summary['deleted']} dirs={summary['empty_dirs']} "
                          f"freed={fmt_size(summary['freed'])}")
