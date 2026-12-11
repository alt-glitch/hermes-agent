"""The gateway's dynamic webhook routes in `<home>/webhook_subscriptions.json` (`{name: route}`, mode 0600:
each route holds its HMAC secret).

Every change is one locked read-modify-write on `.webhook_subscriptions.lock` (the lock `main` takes), so a
route another writer added meanwhile is never lost, and the file is published by an atomic rename that is
owner-only before it lands. Routes are kept as the JSON they are; a reader that finds the file unreadable or
not an object sees no routes.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

from hermes.core.json import JsonObject

FILE = "webhook_subscriptions.json"
LOCK = ".webhook_subscriptions.lock"


def read(home: Path) -> JsonObject:
    """The routes, lock-free (writers publish whole files)."""
    try:
        data = json.loads((home / FILE).read_bytes().decode("utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def change[T](home: Path, edit: Callable[[JsonObject], T]) -> T:
    """Lock, re-read, apply *edit* to the routes, publish (0600, `main`'s two-space JSON)."""
    from hermes.core.fs import FileLock, write_secret

    with FileLock(home / LOCK):
        routes = read(home)
        result = edit(routes)
        write_secret(home / FILE, json.dumps(routes, indent=2, ensure_ascii=False))
        return result


def remove(home: Path, name: str) -> bool:
    """Drop the route *name* (lowercased, as `main` names routes); False when there is none."""
    key = name.strip().lower()

    def drop(routes: JsonObject) -> bool:
        return routes.pop(key, None) is not None

    return change(home, drop)


__all__ = ["FILE", "LOCK", "change", "read", "remove"]
