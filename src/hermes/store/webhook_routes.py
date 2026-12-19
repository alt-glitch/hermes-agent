"""Dynamic webhook subscriptions (`webhook_subscriptions.json`), written by `hermes webhook` and the desktop's
Webhooks page (RPC `webhooks.*`) and read by the gateway's receiver.

Readers see a snapshot of the last atomic publish. Writers re-read under the same lock as
main and publish owner-only files because every route contains a credential. An unreadable
snapshot can look empty to a reader, but cannot be overwritten by an edit.
"""

import json
from collections.abc import Callable
from pathlib import Path

from hermes.core.fs import FileLock, write_secret
from hermes.core.json import JsonObject, parse_object

FILE = "webhook_subscriptions.json"
LOCK = ".webhook_subscriptions.lock"


class SubscriptionConflict(ValueError):
    """The route changed between selecting its profile/secret and acquiring the write lock."""


def _load(home: Path) -> JsonObject:
    try:
        return parse_object((home / FILE).read_bytes().decode("utf-8-sig"))
    except FileNotFoundError:
        return {}


def read(home: Path) -> JsonObject:
    try:
        return _load(home)
    except (OSError, ValueError):
        return {}


def change[T](home: Path, edit: Callable[[JsonObject], T]) -> T:
    """Lock, re-read, apply *edit* to the routes, publish (0600, main's two-space JSON)."""
    with FileLock(home / LOCK):
        routes = _load(home)
        result = edit(routes)
        write_secret(home / FILE, json.dumps(routes, indent=2, ensure_ascii=False))
        return result


def replace(home: Path, name: str, route: JsonObject, snapshot: JsonObject) -> None:
    """Only replace the selected route if unchanged. An update never enables a disabled route."""
    def publish(routes: JsonObject) -> None:
        current = routes.get(name)
        if (name in routes) != (name in snapshot) or current != snapshot.get(name):
            raise SubscriptionConflict(f"Webhook subscription '{name}' changed concurrently; retry the operation.")
        if isinstance(current, dict) and current.get("enabled") is False:
            route["enabled"] = False
        routes[name] = route

    change(home, publish)


def remove(home: Path, name: str) -> bool:
    """Drop the route *name* (lowercased, as main names routes); False when there is none."""
    key = name.strip().lower()

    def drop(routes: JsonObject) -> None:
        del routes[key]

    try:
        change(home, drop)
    except KeyError:
        return False
    return True


__all__ = ["FILE", "LOCK", "SubscriptionConflict", "change", "read", "remove", "replace"]
