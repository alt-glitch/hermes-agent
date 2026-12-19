"""Which conversation a chat's message goes to.

A route is the `gateway_routing` row `main` kept (scope = the profile's absolute `<home>/sessions`
path): a label (`main`'s session key) naming the conversation's session id, and the origin (the chat
that made it, `main`'s `SessionSource.to_dict()`). A chat's identity is its `keys.Address`; its
label starts as `main`'s raw join, so an upgraded gateway keeps every chat in the conversation
`main` stored for it, with the label unchanged. Because the join is lossy, `resolve` checks the
origin stored under a label before taking it: the same address is the same conversation; another
address that the stored origin provably is (it reproduces the label) is a collision, and the
newcomer takes the next free label `<label>#2`, `#3`, ... (GD-03 by construction, not by format).
A route with no origin, or one whose origin does not reproduce its own label (fields `main`
rewrote), is read as `main` read it: the same conversation.

One process serves a profile's chats (the token lock), so the in-memory maps are the truth while
it runs; the table is written through when a route is made or moved. A route to a session that has
ended (another surface closed it) is not followed: the chat starts a new one.

Every route made or moved also rewrites `<home>/sessions/sessions.json`, the legacy mirror `main`
still writes by default (`write_sessions_json: true`) and documents for users' own tools; it is
never read back.

A route is made when a chat's first message is admitted, before the agent stores the session's
row: the next message of the chat, arriving while the first turn is still being set up, finds the
same conversation. The row's peer columns (`session_key`, `chat_id`, `origin_json`, ...) are
stamped once it exists (`stamp`).
"""

import dataclasses
import datetime
import json
import logging
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from hermes.core import ids
from hermes.core.ids import InvalidId, SessionId, stored_session_id
from hermes.core.json import JsonObject
from hermes.gateway.keys import Address, KeyPolicy, address, stored_addresses
from hermes.gateway.types import ChatRef, PlatformMessageId, Sender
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
    session: SessionId
    created: bool   # the conversation's row is not stamped yet: its first turn will stamp it

    @property
    def live_session(self) -> SessionId:
        return live_session(self.session)


def live_session(stored: str) -> SessionId:
    """Validate a stored route before using its conversation as a live RPC target."""
    return stored_session_id(stored)


def new_session_id(now: datetime.datetime | None = None) -> SessionId:
    """`main`'s gateway id: the stamp and 8 hex digits."""
    return ids.new_session_id(now, hex_digits=8)


def origin(chat: ChatRef, sender: Sender, message_id: PlatformMessageId | None, profile: str) -> JsonObject:
    """`main`'s `SessionSource.to_dict()`, key order included (a stored contract)."""
    data: JsonObject = {"platform": chat.platform, "chat_id": chat.chat_id, "chat_name": chat.name,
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


def entry(key: str, session: str, chat: ChatRef, display: str | None, source: JsonObject, *,
          fresh_reset: bool) -> JsonObject:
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
        self._labels: dict[Address, str] = {}   # resolved here: address -> its label
        self._current: dict[str, SessionId] = {}  # label -> session
        self._fresh: set[SessionId] = set()          # made here, row not yet stamped
        self._lock = threading.Lock()

    def resolve(self, chat: ChatRef, sender: Sender) -> str:
        """The label of the chat's conversation: `main`'s, unless another conversation holds it."""
        with self._lock:
            return self._resolve(address(chat, sender, self.policy), chat, sender)

    def _resolve(self, here: Address, chat: ChatRef, sender: Sender) -> str:
        known = self._labels.get(here)
        if known is not None:
            return known
        base = label = here.label(self.profile)
        n = 1
        while (stored := self.routes.get(self.scope, label)) is not None and not _same(
                stored.get("origin"), here, label, self.profile):
            n += 1
            label = f"{base}#{n}"
            log.info("route %r belongs to another chat; this one is told apart as %r", base, label)
        if stored is not None and not isinstance(stored.get("origin"), dict):
            self._fill_origin(label, stored, chat, sender)
        # A probe (e.g. thread following) cannot reserve a label. Cache only admitted chats.
        return label

    def current(self, key: str) -> SessionId | None:
        """An already routed chat. A stop must never open a new session."""
        with self._lock:
            session = self._current.get(key)
        try:
            return live_session(session) if session is not None else None
        except InvalidId:
            # Do not pass an invalid imported route into a live session or change the stored route.
            return None

    def exists(self, chat: ChatRef, sender: Sender) -> bool:
        """Whether the chat already has a conversation that has not ended (nothing is made)."""
        with self._lock:
            key = self._resolve(address(chat, sender, self.policy), chat, sender)
            if key in self._current:
                return True
            stored = self.routes.get(self.scope, key)
            return stored is not None and self.routes.is_open(stored["session_id"]) is not False

    def route(self, chat: ChatRef, sender: Sender, message_id: PlatformMessageId | None) -> Route:
        """The chat's conversation, made now if it has none."""
        with self._lock:
            here = address(chat, sender, self.policy)
            key = self._resolve(here, chat, sender)
            known = self._current.get(key)
            if known is not None:
                return Route(key, known, known in self._fresh)
            stored = self.routes.get(self.scope, key) or self._adopt_legacy_slack(key, chat, sender, message_id)
            if stored is not None and self.routes.is_open(stored["session_id"]) is not False:
                # Validated where it is used (`live_session`): an unusable stored id refuses that message once.
                session = SessionId(stored["session_id"])
                self._labels[here] = key
                self._current[key] = session
                return Route(key, session, False)
            return self._make(key, chat, sender, message_id, fresh_reset=False)

    def _adopt_legacy_slack(self, key: str, chat: ChatRef, sender: Sender, message_id: PlatformMessageId | None
                            ) -> dict[str, Any] | None:
        """`main`'s one-time move of a Slack route keyed before keys carried the workspace
        (`gateway/session_recovery.py` `_adopt_legacy_slack_entry`): the route under the key without
        the team is moved to this chat's key when its origin names the same team, or names none and
        the chat is a DM (a channel id can repeat across workspaces, so a team-less channel is
        refused). Moved, not copied, so a second workspace cannot attach to the same conversation."""
        if chat.platform != "slack" or not chat.scope_id:
            return None
        unscoped = dataclasses.replace(address(chat, sender, self.policy), scope=None)
        legacy = unscoped.label(self.profile)
        if legacy == key or legacy in self._current:
            return None
        stored = self.routes.get(self.scope, legacy)
        if stored is None:
            return None
        source = stored.get("origin")
        team = (source.get("scope_id") or source.get("guild_id")) if isinstance(source, dict) else None
        if not (team == chat.scope_id if team else chat.is_dm):
            return None
        # The old colon join can name a different thread or participant in the same team.
        if isinstance(source, dict) and not any(
            dataclasses.replace(candidate, scope=None) == unscoped for candidate in stored_addresses(source)
        ):
            return None
        moved = {**stored, "session_key": key, "platform": chat.platform, "chat_type": chat.chat_type.value,
                 "origin": origin(chat, sender, message_id, self.profile)}
        if not self.routes.move(self.scope, legacy, key, moved, datetime.datetime.now().timestamp()):
            return None
        log.info("slack: route %r adopted as %r (keys now carry the workspace)", legacy, key)
        peer = Peer(source=chat.platform, session_key=key, chat_id=chat.chat_id or None,
                    chat_type=chat.chat_type.value, thread_id=chat.thread_id, user_id=sender.id,
                    display_name=chat.name, origin_json=json.dumps(moved["origin"]))
        self.routes.stamp(str(stored["session_id"]), peer)
        self._write_mirror()
        return moved

    def reset(self, chat: ChatRef, sender: Sender, message_id: PlatformMessageId | None,
              at: float) -> tuple[SessionId | None, Route]:
        """`/new`: the chat's next message starts a new conversation; the old one is ended."""
        with self._lock:
            key = self._resolve(address(chat, sender, self.policy), chat, sender)
            old = self._current.pop(key, None)
            if old is None:
                stored = self.routes.get(self.scope, key)
                old = ids.stored_session_id(stored["session_id"]) if stored else None
            if old is not None:
                self.routes.end(old, RESET_REASON, at)
            return old, self._make(key, chat, sender, message_id, fresh_reset=True)

    def yolo(self, key: str) -> bool | None:
        """The chat's `/yolo` bypass as its route stores it: on, off, or None when nobody toggled it (the launch
        policy holds). `main`'s tri-state `yolo_toggle`; a route written before it has only `yolo`, whose False also
        meant "never toggled", so only its True counts (gateway/session.py `SessionEntry.from_dict`)."""
        stored = self.routes.get(self.scope, key)
        if stored is None:
            return None
        if "yolo_toggle" in stored:
            toggle = stored["yolo_toggle"]
            return toggle if isinstance(toggle, bool) else None
        return True if stored.get("yolo") is True else None

    def set_yolo(self, key: str, on: bool | None) -> bool:
        """Store the chat's `/yolo` bypass on its route (`main`'s `set_session_yolo`), so a restart keeps it; False
        when the chat has no route."""
        with self._lock:
            stored = self.routes.get(self.scope, key)
            if stored is None:
                return False
            changed = {**stored, "yolo": on is True, "yolo_toggle": on,
                       "updated_at": datetime.datetime.now().isoformat()}
            self.routes.put(self.scope, key, changed, datetime.datetime.now().timestamp())
            self._write_mirror()
            return True

    def _fill_origin(self, key: str, stored: dict[str, Any], chat: ChatRef, sender: Sender) -> None:
        """A route saved without its origin gets the first chat that uses it (`main` does the same,
        gateway/session.py:1157), so a later collision under its label can be told apart."""
        filled = {**stored, "origin": origin(chat, sender, None, self.profile)}
        self.routes.put(self.scope, key, filled, datetime.datetime.now().timestamp())

    def _make(self, key: str, chat: ChatRef, sender: Sender, message_id: PlatformMessageId | None, *,
              fresh_reset: bool) -> Route:
        session = new_session_id()
        source = origin(chat, sender, message_id, self.profile)
        self.routes.put(self.scope, key, entry(key, session, chat, chat.name, source, fresh_reset=fresh_reset),
                        datetime.datetime.now().timestamp())
        self._labels[address(chat, sender, self.policy)] = key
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

    def stamp(self, session: SessionId, key: str, chat: ChatRef, sender: Sender,
              message_id: PlatformMessageId | None) -> None:
        """Fill the session row's peer columns once the agent has stored it."""
        source = origin(chat, sender, message_id, self.profile)
        with self._lock:
            self._fresh.discard(session)
        self.routes.stamp(session, Peer(source=chat.platform, session_key=key, chat_id=chat.chat_id or None,
                                        chat_type=chat.chat_type.value, thread_id=chat.thread_id, user_id=sender.id,
                                        display_name=chat.name, origin_json=json.dumps(source)))


def _same(stored: object, here: Address, label: str, profile: str) -> bool:
    """Test the stored label against the origin under every supported isolation policy.
    A literal ID may end in #2, just like the label assigned to a second chat. Check both
    possibilities before falling back to main's behavior for an unreproducible origin."""
    if not isinstance(stored, dict):
        return True
    candidates = set(stored_addresses(stored))
    if here in candidates:
        return True
    base, _, suffix = label.rpartition("#")
    labels = {candidate.label(profile) for candidate in candidates}
    if label in labels:
        return False
    return not (suffix.isdecimal() and base in labels)
