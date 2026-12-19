"""Bringing a profile's ``config.yaml`` from an older ``_config_version`` to this build's, on disk.

``main`` does this on the first start after an update (its boot maintenance): it copies
``config.yaml`` and ``.env`` beside themselves as ``<name>.bak-<UTC stamp>``, runs the ladder and
writes the file. This module is that pass, for any caller that has gathered the ladder's
``migrations.Context``:

- ``due(raw)`` is the cheap test every start makes: a stamp behind this build's (and not below the
  support floor), or the current stamp with a step that runs whatever the stamp says still due.
  A newer build's stamp and a stamp below the floor are left alone, as ``main`` leaves them; so is
  an unstamped (or missing) file, unless its home's AGENT_BROWSER_* settings are still to move.
- ``upgrade(root, context)`` takes ``config.yaml``'s lock, reads the file inside it, and when the
  pass is still due copies both files first, runs the pass's effects (each idempotent) and only then
  writes the migrated document, editing only what differs so the user's comments stay. Interrupted
  before the write, the file is as it was and the next start runs the same pass; after it, nothing
  is due. The way back: the file is stamped with ``main``'s own number for the same document, so
  ``main`` reads it and runs nothing.
"""

import os
import re
import shutil
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from hermes.core.config import migrations, schema
from hermes.core.config.env import EnvFile
from hermes.core.config.migration_table import (
    SUPPORT_FLOOR,
    ClearEnv,
    Effect,
    MakeDir,
    RemoveEnvIfEquals,
    StripSoulProtocol,
)
from hermes.core.config.store import ConfigStore, Unreadable, read_tree
from hermes.core.config.yaml import Document

__all__ = ["Upgraded", "due", "upgrade"]


@dataclass(frozen=True, slots=True)
class Upgraded:
    """What one pass did."""

    from_version: int | None  # None: the file had no stamp, or there was no file
    to_version: int
    backups: tuple[Path, ...]  # the copies taken before the first change, config.yaml's first
    applied: tuple[str, ...]  # the ladder steps that changed something
    notices: tuple[str, ...]  # every line the pass would print when not quiet, in order
    startup_notices: tuple[str, ...]  # the lines the user must see even when the pass is quiet
    warnings: tuple[str, ...]
    added: tuple[str, ...] = ()  # what changed, one item each (`hermes update` lists them: `main`'s config_added)


def stamp_of(raw: Mapping[str, Any]) -> int | None:
    """The file's ``_config_version`` as ``main`` reads it; None when there is none."""
    if "_config_version" not in raw:
        return None
    value = raw["_config_version"]
    if isinstance(value, bool):
        return 0
    try:
        return max(int(str(value).strip()), 0)
    except ValueError:
        return 0


def due(raw: Mapping[str, Any], defaults: Mapping[str, Any] | None = None) -> bool:
    """Whether a pass would change ``raw`` (the parsed config.yaml). At the current stamp only the
    steps that run whatever the stamp says are probed, on the document alone (``main``'s
    ``migration_due``)."""
    stamp = stamp_of(raw)
    if stamp is None or stamp < SUPPORT_FLOOR or stamp > migrations.CONFIG_VERSION:
        return False
    if stamp < migrations.CONFIG_VERSION:
        return True
    probe = migrations.migrate(raw, migrations.Context(defaults=defaults or schema.defaults(), home_label=""))
    return probe.changed


def upgrade(root: Path, context: Callable[[Mapping[str, Any], str], migrations.Context], *,
            environ: Mapping[str, str] = os.environ, clock: Callable[[], float] = time.time,
            explicit: bool = False) -> Upgraded | None:
    """Run the pass on ``root``'s config.yaml when it is due; None when nothing was. ``context`` is
    called with the parsed file and its text, inside the lock, only when a pass may run.
    ``Unreadable`` when the file cannot be read: it is never replaced.

    Explicit migration also checks MCP entries at the current stamp, handles
    unstamped files, and reports refusals. Only reformat .env after successfully
    reading config.yaml under its lock.

    At startup, an unstamped or missing file is left alone unless the home still sets AGENT_BROWSER_*
    values the v52 move would carry into ``browser.*``: those would be lost (nothing reads them any
    more), so the file gets the steps an unstamped file takes and its stamp; a missing one is created."""
    store = ConfigStore(root)
    path = store.config_path
    if not explicit:
        try:
            raw: Mapping[str, Any] = read_tree(path)
        except FileNotFoundError:
            raw = {}
        if stamp_of(raw) is None and not _browser_env_set(store, environ):
            return None
        if stamp_of(raw) is not None and not due(raw):
            return None
    done: list[Upgraded] = []

    def change(doc: Document) -> None:
        existed = path.exists()
        stamp = stamp_of(doc.data)
        # Another process may have finished the upgrade while this one waited.
        if not explicit and stamp is not None and not due(doc.data):
            return
        ctx = context(doc.data, doc.text)
        if stamp is None and not ((explicit and existed) or migrations.agent_browser_pending(doc.data, ctx)):
            return
        migrated = migrations.migrate(doc.data, ctx)
        if not explicit and (migrated.refusal is not None or not migrated.changed):
            return
        backups = _backup((path, store.env_path), clock()) if existed and migrated.changed else ()
        warnings = list(migrated.warnings)
        notices = list(migrated.notices)
        for effect in sorted(migrated.effects, key=lambda e: -e.at):  # later positions first: indexes hold
            notices[effect.at:effect.at] = _run(effect, store, environ, warnings)
        if migrated.changed:
            doc.replace(dict(migrated.doc))
        done.append(Upgraded(stamp, migrated.to_version or stamp or 0, backups, migrated.applied, tuple(notices),
                             migrated.startup_notices, tuple(warnings), migrated.added))

    def migrate(doc: Document) -> None:
        change(doc)
        # Never normalize before validation and the backup of the original.
        if explicit and store.env_path.exists():
            store.update_env(EnvFile.normalize)

    store.update(migrate)
    return done[0] if done else None


def _browser_env_set(store: ConfigStore, environ: Mapping[str, str]) -> bool:
    """The cheap test before an unstamped file's pass: any AGENT_BROWSER_* value at all."""
    return any(name.startswith("AGENT_BROWSER_") and value.strip()
               for source in (store.env().raw, environ) for name, value in source.items())


def _backup(paths: tuple[Path, ...], now: float) -> tuple[Path, ...]:
    """``<name>.bak-<UTC stamp>`` beside each existing file (``.N`` added when taken), owner-only,
    the file's times kept: the names ``main``'s update left in every home."""
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(now))
    made = []
    for path in paths:
        if not path.is_file():
            continue
        target = path.with_name(f"{path.name}.bak-{stamp}")
        index = 0
        while target.exists():
            index += 1
            target = path.with_name(f"{path.name}.bak-{stamp}.{index}")
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as out:
            out.write(path.read_bytes())
        shutil.copystat(path, target)
        os.chmod(target, 0o600)
        made.append(target)
    return tuple(made)


def _run(effect: Effect, store: ConfigStore, environ: Mapping[str, str], warnings: list[str]) -> list[str]:
    """Perform one effect; the lines it prints."""
    if isinstance(effect, ClearEnv):
        return store.update_env(lambda env: _clear(env, effect, environ))
    if isinstance(effect, RemoveEnvIfEquals):
        current = store.env().get(effect.name)
        if (current if current is not None else environ.get(effect.name, "")).strip() != effect.value:
            return []
        store.update_env(lambda env: env.delete(effect.name))
        return [effect.notice]
    if isinstance(effect, MakeDir):
        where = store.root.joinpath(*effect.parts)
        try:
            where.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            warnings.append(effect.warning.format(path=where, error=error))
        return []
    if isinstance(effect, StripSoulProtocol):
        cleaned = _strip_soul(store.root, effect.heading)
        return [effect.notice.format(profiles=", ".join(cleaned))] if cleaned else []
    return []


def _clear(env: EnvFile, effect: ClearEnv, environ: Mapping[str, str]) -> list[str]:
    names = [n for n in effect.names if (env.get(n) or environ.get(n) or "").strip()]
    for name in names:
        env.set(name, "")
    return [effect.notice.format(name=name) for name in names]


def _strip_soul(home: Path, heading: str) -> list[str]:
    """Remove the section under ``heading`` (through the next H2 or the end) from the SOUL.md of
    the default profile and every live named profile of ``home``'s root."""
    from hermes.core.home import Home, ProfileStore

    root = Home.at(home).root
    homes = [("default", root)] + [(p.name, ProfileStore(root).home(p).path) for p in ProfileStore(root).profiles()]
    section = re.compile(r"\n*" + re.escape(heading) + r"[ \t]*\n.*?(?=\n## |\Z)", re.DOTALL)
    cleaned = []
    for name, where in homes:
        soul = where / "SOUL.md"
        try:
            text = soul.read_text(encoding="utf-8-sig") if soul.is_file() else ""
            if heading in text:
                soul.write_text(section.sub("\n", text).strip() + "\n", encoding="utf-8")
                cleaned.append(name)
        except OSError:
            continue
    return cleaned


def unreadable(error: Unreadable) -> str:
    """The one line a start prints when the file it would upgrade cannot be read."""
    return f"config.yaml could not be read, so it was not upgraded: {error.error}"
