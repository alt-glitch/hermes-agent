"""Webhook routes as values: the static ones from the platform block, the dynamic ones `hermes webhook
subscribe` writes to `<home>/webhook_subscriptions.json` (re-read whenever the file changes; a static
route wins over a dynamic one of the same name).

Every route needs a usable secret (its own or the block's `secret`); `INSECURE_NO_AUTH` turns checking
off and is accepted only on a loopback bind. `signature` pins the scheme (`generic`, `github`, `gitlab`,
`linear`); any other value is an error, never "accept everything". `deliver_only` needs a real target
and excludes `cron_job`; `coalesce` needs a `key` and excludes both. A static route that breaks a rule
keeps the platform down; a dynamic one is skipped with a warning.
"""
from __future__ import annotations

import json
import logging
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TypeGuard

from hermes.core.secret import Secret

log = logging.getLogger("hermes.gateway.platforms.webhook")

INSECURE = "INSECURE_NO_AUTH"
SCHEMES: Mapping[str, frozenset[str]] = {
    "generic": frozenset({"v2", "standard"}),
    "github": frozenset({"github"}),
    "gitlab": frozenset({"gitlab", "standard"}),
    "linear": frozenset({"linear"}),
}
UNPINNED = frozenset().union(*SCHEMES.values())
LOOPBACK = frozenset({"127.0.0.1", "localhost", "::1", "ip6-localhost", "ip6-loopback"})
SUBSCRIPTIONS = "webhook_subscriptions.json"


class RouteError(ValueError):
    """A route that must not be served as written."""


@dataclass(frozen=True, slots=True)
class Route:
    name: str
    secret: Secret
    signature: str | None = None
    events: tuple[str, ...] = ()
    prompt: str = ""
    filters: Any = None
    script: str | None = None
    skills: tuple[str, ...] = ()
    deliver: str = "log"
    deliver_extra: Mapping[str, Any] = field(default_factory=dict)
    deliver_only: bool = False
    cron_job: str | None = None
    coalesce: Mapping[str, Any] | None = None
    profile: Any = "default"
    enabled: bool = True
    mirror: bool = False

    @property
    def unsigned(self) -> bool:
        """The route checks no signature (`INSECURE_NO_AUTH`, loopback only)."""
        return self.secret == Secret(INSECURE)

    @property
    def schemes(self) -> frozenset[str]:
        return UNPINNED if self.signature is None else SCHEMES.get(self.signature, frozenset())

    def serves(self, profile: str | None) -> bool:
        """Whether a request for *profile* (None: no `/p/<profile>/` prefix) may use this route; a
        blank or non-text `profile` serves nobody."""
        return isinstance(self.profile, str) and bool(self.profile.strip()) and \
            self.profile.strip() == (profile or "default")


def usable(secret: object) -> TypeGuard[str]:
    return isinstance(secret, str) and bool(secret.strip())


def parse(name: str, raw: Mapping[str, Any], default_secret: Secret | None, host: str) -> Route:
    """The route *raw* names, or `RouteError` saying what is wrong with it. *default_secret* is the
    block's (`WEBHOOK_SECRET` or `secret`), for a route that names none."""
    own = raw.get("secret") if "secret" in raw else None
    secret = Secret(own) if usable(own) else None if "secret" in raw else default_secret
    if secret is None:
        raise RouteError(f"[webhook] Route '{name}' HMAC secret is missing, blank, or not a string. Set 'secret' on "
                         f"the route or globally. For testing without auth, set secret to '{INSECURE}'.")
    if secret == Secret(INSECURE) and host.strip().lower() not in LOOPBACK:
        raise RouteError(f"[webhook] Route '{name}' uses INSECURE_NO_AUTH secret but is bound to non-loopback host "
                         f"'{host or None}'. INSECURE_NO_AUTH is for local testing only. Refusing to start to "
                         "prevent accidental exposure.")
    pin = raw.get("signature")
    if pin is not None and not (isinstance(pin, str) and pin in SCHEMES):
        raise RouteError(f"[webhook] Route '{name}' has signature {pin!r}; expected one of "
                         f"{', '.join(sorted(SCHEMES))} (or omit it to accept every supported scheme).")
    deliver = str(raw.get("deliver") or "log")
    if raw.get("deliver_only"):
        if deliver == "log":
            raise RouteError(f"[webhook] Route '{name}' has deliver_only=true but deliver is '{deliver}'. Direct "
                             "delivery requires a real target (telegram, discord, slack, github_comment, etc.).")
        if raw.get("cron_job"):
            raise RouteError(f"[webhook] Route '{name}' sets both deliver_only and cron_job. They are mutually "
                             "exclusive: deliver_only pushes the rendered template as a message, cron_job fires an "
                             "existing cron job (which handles its own delivery).")
    coalesce = raw.get("coalesce")
    if coalesce is not None:
        _check_coalesce(name, raw, coalesce)
    extra = raw.get("deliver_extra")
    return Route(
        name=name, secret=secret, signature=pin, events=tuple(str(e) for e in raw.get("events") or ()),
        prompt=str(raw.get("prompt") or ""), filters=raw.get("filters"), script=raw.get("script") or None,
        skills=tuple(str(s) for s in raw.get("skills") or ()), deliver=deliver,
        deliver_extra=dict(extra) if isinstance(extra, Mapping) else {}, deliver_only=bool(raw.get("deliver_only")),
        cron_job=str(raw["cron_job"]) if raw.get("cron_job") else None,
        coalesce=coalesce if isinstance(coalesce, Mapping) else None,
        profile=raw.get("profile", "default"), enabled=raw.get("enabled", True) is not False,
        mirror=raw.get("mirror_to_session") is True)


def _check_coalesce(name: str, raw: Mapping[str, Any], block: object) -> None:
    for exclusive in ("deliver_only", "cron_job"):
        if raw.get(exclusive):
            raise RouteError(f"[webhook] Route '{name}' combines {exclusive} with coalesce. Coalescing only applies "
                             "to agent-mode routes.")
    key = block.get("key") if isinstance(block, Mapping) else None
    if not isinstance(key, str) or not key.strip():
        raise RouteError(f"[webhook] Route '{name}' has a coalesce block without a non-empty string 'key'. Set "
                         "coalesce.key to a payload field (e.g. 'pull_request.number') or a template (e.g. "
                         "'{repository.full_name}#{number}').")
    assert isinstance(block, Mapping)
    for knob in ("window_seconds", "max_wait_seconds"):
        value = block.get(knob)
        if value is not None and (isinstance(value, bool) or not isinstance(value, int | float) or value <= 0):
            raise RouteError(f"[webhook] Route '{name}' coalesce.{knob} must be a positive number, got {value!r}.")


class Table:
    """The routes served now: static ones fixed at start, dynamic ones re-read when their file changes."""

    def __init__(self, static: Mapping[str, Route], path: Path, default_secret: Secret | None, host: str) -> None:
        self.static = dict(static)
        self.path = path
        self.default_secret, self.host = default_secret, host
        self.dynamic: dict[str, Route] = {}
        self._version: tuple[int, int, int] | None = None

    def get(self, name: str) -> Route | None:
        self.reload()
        return self.static.get(name) or self.dynamic.get(name)

    def names(self) -> list[str]:
        return [*self.dynamic, *self.static]

    def reload(self) -> None:
        try:
            stat = os.stat(self.path)
        except FileNotFoundError:
            self.dynamic, self._version = {}, None
            return
        except OSError as error:
            log.error("[webhook] Failed to read dynamic routes: %s", error)
            return
        version = (stat.st_mtime_ns, stat.st_size, stat.st_ino)
        if version == self._version:
            return
        self._version = version
        try:
            data = json.loads(self.path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as error:
            log.error("[webhook] Failed to parse dynamic routes: %s", error)
            return
        if not isinstance(data, dict):
            return
        found: dict[str, Route] = {}
        for name, raw in data.items():
            if not isinstance(raw, Mapping) or name in self.static:
                continue
            try:
                found[name] = parse(name, raw, self.default_secret, self.host)
            except RouteError as error:
                log.warning("%s Dynamic route skipped.", error)
        self.dynamic = found
        log.info("[webhook] Reloaded %d dynamic route(s): %s", len(found), ", ".join(found) or "(none)")
