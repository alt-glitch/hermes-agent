"""Which conversation a chat's message goes to.

The route of a session key is the `gateway_routing` row `main` kept (scope = the profile's
absolute `<home>/sessions` path), so an upgraded gateway keeps every chat in its conversation. One
process serves a profile's chats (the token lock), so the in-memory map is the truth while it
runs; the table is written through when a route is made or moved. A route to a session that has
ended (another surface closed it) is not followed: the chat starts a new one.

Every route made or moved also rewrites `<home>/sessions/sessions.json`, the legacy mirror `main`
still writes by default (`write_sessions_json: true`) and documents for users' own tools; it is
never read back.

A route is made when a chat's first message is admitted, before the agent stores the session's
row: the next message of the chat, arriving while the first turn is still being set up, finds the
same conversation. The row's peer columns (`session_key`, `chat_id`, `origin_json`, ...) are
stamped once it exists (`stamp`).
"""
from __future__ import annotations

import datetime
import json
import logging
import secrets
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from hermes.gateway.keys import KeyPolicy, session_key
from hermes.gateway.types import ChatRef, Sender
from hermes.store.routes import Peer, Routes

log = logging.getLogger("hermes.gateway")

RESET_REASON = "session_reset"
MIRROR_README = (
    "LEGACY MIRROR of the gateway routing index (the primary copy lives in the gateway_routing table in "
    "~/.hermes/state.db). Maps messaging session keys (agent:main:<platform>:...) to active session IDs. This is "
    "NOT the session list. ALL sessions (CLI, TUI, and gateway) live in ~/.hermes/state.db and are shown by "
    "`hermes sessions list` and `/sessions`. Disable this file with `gateway.write_sessions_json: false` in "
    "config.yaml.")


@dataclass(frozen=True, slots=True)
class Route:
    key: str
    session: str
    created: bool   # the conversation's row is not stamped yet: its first turn will stamp it


def new_session_id(now: datetime.datetime | None = None) -> str:
    now = now or datetime.datetime.now()
    return f"{now:%Y%m%d_%H%M%S}_{secrets.token_hex(4)}"


def origin(chat: ChatRef, sender: Sender, message_id: str | None, profile: str) -> dict[str, Any]:
    """`main`'s `SessionSource.to_dict()`, key order included (a stored contract)."""
    data: dict[str, Any] = {"platform": chat.platform, "chat_id": chat.chat_id, "chat_name": chat.name,
                            "chat_type": chat.chat_type.value, "user_id": sender.id, "user_name": sender.name,
                            "thread_id": chat.thread_id, "chat_topic": chat.topic}
    if sender.id_alt:
        data["user_id_alt"] = sender.id_alt
    if chat.scope_id:
        data["scope_id"] = data["guild_id"] = chat.scope_id
    if message_id:
        data["message_id"] = message_id
    if profile not in ("", "default"):
        data["profile"] = profile
    if chat.prospective_thread_id:
        data["prospective_thread_id"] = chat.prospective_thread_id
    if chat.shared:
        data["shared_session"] = True
    return data


def entry(key: str, session: str, chat: ChatRef, display: str | None, source: dict[str, Any], *,
          fresh_reset: bool) -> dict[str, Any]:
    """`main`'s SessionEntry document for a route (the fields `main` reads back, in its order)."""
    now = datetime.datetime.now().isoformat()
    return {
        "session_key": key, "session_id": session, "created_at": now, "updated_at": now, "display_name": display,
        "platform": chat.platform, "chat_type": chat.chat_type.value, "metadata": {},
        "input_tokens": 0, "output_tokens": 0, "cache_read_tokens": 0, "cache_write_tokens": 0, "total_tokens": 0,
        "last_prompt_tokens": 0, "estimated_cost_usd": 0.0, "cost_status": "unknown", "expiry_finalized": False,
        "suspended": False, "resume_pending": False, "resume_reason": None, "yolo": False, "yolo_toggle": None,
        "last_resume_marked_at": None, "active_turn_token": None, "active_turn_started_at": None,
        "is_fresh_reset": fresh_reset, "was_auto_reset": False, "auto_reset_reason": None,
        "reset_had_activity": False, "prev_session_id": None, "origin": source,
    }


class Router:
    def __init__(self, routes: Routes, scope: str, profile: str, policy: KeyPolicy, *,
                 mirror: Path | None = None) -> None:
        self.routes = routes
        self.scope = scope
        self.profile = profile
        self.policy = policy
        self.mirror = mirror
        self._current: dict[str, str] = {}
        self._fresh: set[str] = set()   # made here, row not yet stamped
        self._lock = threading.Lock()

    def key(self, chat: ChatRef, sender: Sender) -> str:
        return session_key(chat, sender, self.policy, self.profile)

    def route(self, chat: ChatRef, sender: Sender, message_id: str | None) -> Route:
        """The chat's conversation, made now if it has none."""
        key = self.key(chat, sender)
        with self._lock:
            known = self._current.get(key)
            if known is not None:
                return Route(key, known, known in self._fresh)
            stored = self.routes.get(self.scope, key)
            if stored is not None and self.routes.is_open(stored["session_id"]) is not False:
                self._current[key] = stored["session_id"]
                return Route(key, stored["session_id"], False)
            return self._make(key, chat, sender, message_id, fresh_reset=False)

    def reset(self, chat: ChatRef, sender: Sender, message_id: str | None, at: float) -> tuple[str | None, Route]:
        """`/new`: the chat's next message starts a new conversation; the old one is ended."""
        key = self.key(chat, sender)
        with self._lock:
            old = self._current.pop(key, None)
            if old is None:
                stored = self.routes.get(self.scope, key)
                old = stored["session_id"] if stored else None
            if old is not None:
                self.routes.end(old, RESET_REASON, at)
            return old, self._make(key, chat, sender, message_id, fresh_reset=True)

    def _make(self, key: str, chat: ChatRef, sender: Sender, message_id: str | None, *, fresh_reset: bool) -> Route:
        session = new_session_id()
        source = origin(chat, sender, message_id, self.profile)
        self.routes.put(self.scope, key, entry(key, session, chat, chat.name, source, fresh_reset=fresh_reset),
                        datetime.datetime.now().timestamp())
        self._current[key] = session
        self._fresh.add(session)
        self._write_mirror()
        return Route(key, session, True)

    def _write_mirror(self) -> None:
        """`main`'s bytes: indent 2, raw UTF-8, mode 0600, no trailing newline."""
        if self.mirror is None:
            return
        from hermes.core.fs import atomic_write

        document = {"_README": MIRROR_README, **self.routes.scope(self.scope)}
        try:
            self.mirror.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(self.mirror, json.dumps(document, indent=2, ensure_ascii=False), mode=0o600)
        except OSError as error:
            log.warning("could not write %s: %s", self.mirror, error)

    def stamp(self, session: str, key: str, chat: ChatRef, sender: Sender, message_id: str | None) -> None:
        """Fill the session row's peer columns once the agent has stored it."""
        source = origin(chat, sender, message_id, self.profile)
        with self._lock:
            self._fresh.discard(session)
        self.routes.stamp(session, Peer(source=chat.platform, session_key=key, chat_id=chat.chat_id or None,
                                        chat_type=chat.chat_type.value, thread_id=chat.thread_id, user_id=sender.id,
                                        display_name=chat.name, origin_json=json.dumps(source)))
