"""The skill commands a server last offered, per scope, and what `/reload skills` found against them (`main`'s
`_last_interactive_skill_commands_by_key` and `diff_command_snapshots`). A scope is the platform and the project
skill folders a conversation's folder adds (`main` keys by platform, home and project; a server serves one home).
Plain data: the server's assembly holds one without loading the skill catalog or the slash commands."""

import threading
from collections.abc import Mapping
from dataclasses import dataclass

# (platform, the project skill folders in effect): conversations in folders without project skills share one.
type Scope = tuple[str, tuple[str, ...]]


@dataclass(frozen=True, slots=True)
class SkillsReloaded:
    """What `/reload skills` found against the skill commands this server last offered (`main`'s
    `diff_command_snapshots`): (name, description) pairs, a removed one with the description it had; *total*
    the commands now."""

    added: tuple[tuple[str, str], ...]
    removed: tuple[tuple[str, str], ...]
    total: int


class Offered:
    """The skill commands this server last offered or rescanned, per `Scope`: what `/reload skills` compares a
    fresh scan with (`main`'s `_last_interactive_skill_commands_by_key`). One per server."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._views: dict[Scope, dict[str, str]] = {}

    def offer(self, key: Scope, view: Mapping[str, str]) -> None:
        with self._lock:
            self._views[key] = dict(view)

    def rescan(self, key: Scope, view: Mapping[str, str]) -> SkillsReloaded:
        """*view* is now offered; what changed since the last one. A first look finds nothing changed (`main`
        compares with the scan it cached when it first listed the commands)."""
        with self._lock:
            before = self._views.get(key, dict(view))
            self._views[key] = dict(view)
        return SkillsReloaded(tuple((name, view[name]) for name in sorted(view.keys() - before.keys())),
                              tuple((name, before[name]) for name in sorted(before.keys() - view.keys())), len(view))
