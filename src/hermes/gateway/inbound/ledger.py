"""The gateway's durable ledger: `<home>/gateway/ledger.db`, one file per profile.

`inbound` admits each platform message once (`formal/gateway_delivery/InboundDedupeNew.tla`): the
row keyed by (platform, bot, chat, message, edit) is inserted before the adapter acknowledges the
message, and an insert that hits the key ends there, whatever the row's state, so a redelivery
after a reconnect, an adapter swap or a restart never acts twice and never waits on the first
(GD-04, GD-11). The row also carries the request id the message became and the `ReplyTarget`
its writes go to, so a turn that runs after a restart still answers in the right chat and thread.
A text message also keeps its `Inbound` until its turn starts (`started`): one the process held
(a burst waiting to be joined, or an input queued behind a turn whose conversation is not stored
yet, which only lives in memory) when it died is sent again at the next start (`unsent`); a resend
of an input the session had queued durably is recognised by its request id and runs once.

A reply's outbound write log is not here: a reply in flight when the process dies is not
resumed (its turn's outcome is unknown), so the log lives with the reply in memory (`delivery.writes`).

Rows older than `KEEP_DAYS` are pruned at open; platforms redeliver within minutes, not weeks.

How old a kept message is decides whether it is still sent (`unsent`), and the wall clock is the
wrong judge: NTP setting a Raspberry Pi's clock hours forward made a message admitted a second ago
look hours old, and it was dropped. Each row also records the monotonic clock and the boot it was
read in (`hermes.core.proc`'s boot id); within one boot the age is measured on that clock, which no
clock change moves, and only across a reboot on the wall clock.
"""

import dataclasses
import json
import sqlite3
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Final

from hermes.core.proc import ProcessId
from hermes.core.units import EpochSeconds, Seconds, epoch_seconds, seconds
from hermes.gateway.keys import SCOPED
from hermes.gateway.relay_chat import RelayChat
from hermes.gateway.types import (
    ChatRef,
    ChatType,
    Inbound,
    MediaKind,
    MediaRef,
    PlatformMessageId,
    ReplyTarget,
    Sender,
    ids,
)

KEEP_DAYS = 14
ROOM_RUN_PREFIX: Final = "room-run:"
"""The idempotency keys of member turns a group on another install started here."""
_CLOSED: Final = "closed"
"""The digest of a key closed before any request used it: no body hashes to it."""
HOUR: Final = seconds(3600.0)   # an input whose turn never began is resent for this long, then dropped
_SCHEMA = """
CREATE TABLE IF NOT EXISTS inbound (
    platform TEXT NOT NULL,
    bot TEXT NOT NULL,
    chat TEXT NOT NULL,
    message TEXT NOT NULL,
    edit INTEGER NOT NULL,
    request TEXT NOT NULL UNIQUE,
    session TEXT,
    target TEXT NOT NULL,
    admitted_at REAL NOT NULL,
    body TEXT,
    admitted_mono REAL,
    boot TEXT,
    PRIMARY KEY (platform, bot, chat, message, edit)
);
CREATE TABLE IF NOT EXISTS api_requests (
    key TEXT PRIMARY KEY,
    digest TEXT NOT NULL,
    result TEXT,
    admitted_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS api_responses (
    id TEXT PRIMARY KEY,
    session TEXT NOT NULL,
    body TEXT NOT NULL,
    created_at REAL NOT NULL
);
"""


def encode_target(target: ReplyTarget) -> str:
    chat = target.chat
    if isinstance(chat, RelayChat):
        return json.dumps({**dataclasses.asdict(chat), "reply_to": target.reply_to}, separators=(",", ":"))
    return json.dumps({"platform": chat.platform, "chat_id": chat.chat_id, "chat_type": chat.chat_type.value,
                       "thread_id": chat.thread_id, "scope_id": chat.scope_id, "name": chat.name,
                       "reply_to": target.reply_to}, separators=(",", ":"))


def encode_inbound(inbound: Inbound, *, skill: bool = False, skill_revision: str = "",
                   skill_replay: str | None = None) -> str:
    data = dataclasses.asdict(inbound)
    if skill:
        data["_skill"] = True
        if skill_revision:
            data["_skill_revision"] = skill_revision
        if skill_replay is not None:   # a retried skill turn: the text it was first sent with
            data["_skill_replay"] = skill_replay
    return json.dumps(data, separators=(",", ":"))


def decode_inbound(raw: str) -> tuple[Inbound, bool]:
    data = json.loads(raw)
    skill = data.pop("_skill", False) is True
    data.pop("_skill_revision", None)
    data.pop("_skill_replay", None)
    kind = RelayChat if "relay_binding" in data["chat"] else ChatRef
    chat = kind(**(data["chat"] | {"chat_type": ChatType(data["chat"]["chat_type"])}))
    media = tuple(MediaRef(**(m | {"kind": MediaKind(m["kind"])})) for m in data.get("media", ()))
    return Inbound(**(data | {"chat": chat, "sender": Sender(**data["sender"]), "media": media})), skill


def decode_target(raw: str) -> ReplyTarget:
    data = json.loads(raw)
    thread, answered = data.get("thread_id"), data.get("reply_to")
    if "relay_binding" in data:
        data.pop("reply_to")
        data["chat_type"] = ChatType(data["chat_type"])
        return ReplyTarget(RelayChat(**data), ids.platform_message_id(answered) if answered is not None else None)
    chat = ChatRef(platform=data["platform"], chat_id=ids.chat_id(data["chat_id"]),
                   chat_type=ChatType(data["chat_type"]),
                   thread_id=ids.thread_id(thread) if thread is not None else None,
                   scope_id=data.get("scope_id"), name=data.get("name"))
    return ReplyTarget(chat, ids.platform_message_id(answered) if answered is not None else None)


class Ledger:
    def __init__(self, path: Path, *, mono: Callable[[], float] = time.monotonic, boot: str | None = None) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._mono = mono
        self._boot = boot if boot is not None else ProcessId.current().boot_id
        self._conn = sqlite3.connect(path, timeout=10, isolation_level=None, check_same_thread=False)
        self._lock = threading.Lock()
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=wal")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.executescript(_SCHEMA)
            columns = {row[1] for row in self._conn.execute("PRAGMA table_info(inbound)")}
            for column, kind in (("body", "TEXT"), ("admitted_mono", "REAL"), ("boot", "TEXT")):
                if column not in columns:  # a ledger written before the column existed
                    self._conn.execute(f"ALTER TABLE inbound ADD COLUMN {column} {kind}")
            cutoff = time.time() - KEEP_DAYS * 86400
            self._conn.execute("DELETE FROM inbound WHERE admitted_at < ?", (cutoff,))
            # A room turn's key outlives its grants (30 days): a home may replay or close it as long as it may ask.
            self._conn.execute("DELETE FROM api_requests WHERE admitted_at < ? AND (key NOT LIKE ? OR admitted_at < ?)",
                               (time.time() - 86400, ROOM_RUN_PREFIX + "%", time.time() - 30 * 86400))

    @classmethod
    def at_home(cls, home_path: Path) -> Ledger:
        return cls(home_path / "gateway" / "ledger.db")

    def admit(self, platform: str, bot: str, inbound: Inbound, target: ReplyTarget, *, keep: bool) -> str | None:
        """The request id this message becomes, or None when it was admitted before. *keep*: store
        the message itself until `bind` (text that may wait before it reaches its session)."""
        request = uuid.uuid4().hex
        body = encode_inbound(inbound) if keep else None
        chat = inbound.chat
        key: str | bytes = chat.chat_id
        with self._lock:
            if platform in SCOPED and chat.scope_id:
                # A scoped address is a tuple. BLOB keys cannot collide with an opaque text chat id.
                # Honour rows written before workspaces were distinguished on this ledger.
                old = self._conn.execute(
                    "SELECT target FROM inbound WHERE platform=? AND bot=? AND chat=? AND message=? AND edit=?",
                    (platform, bot, chat.chat_id, inbound.message_id, inbound.edit)).fetchone()
                if old and decode_target(old[0]).chat.scope_id in (None, chat.scope_id):
                    return None
                key = json.dumps([chat.scope_id, chat.chat_id]).encode()
            # A retry missing its workspace is ambiguous. Do not execute the same input again.
            elif platform in SCOPED and self._conn.execute(
                "SELECT 1 FROM inbound WHERE platform=? AND bot=? AND message=? AND edit=?"
                " AND typeof(chat)='blob' AND json_extract(target,'$.chat_id')=? LIMIT 1",
                (platform, bot, inbound.message_id, inbound.edit, chat.chat_id)).fetchone():
                return None
            cursor = self._conn.execute(
                "INSERT OR IGNORE INTO inbound (platform, bot, chat, message, edit, request, target, admitted_at,"
                " body, admitted_mono, boot) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (platform, bot, key, inbound.message_id, inbound.edit, request,
                 encode_target(target), time.time(), body, self._mono(), self._boot))
        return request if cursor.rowcount == 1 else None

    def bind(self, requests: list[str], session: str, sent: Inbound | None, *,
             skill: bool = False, skill_revision: str = "", skill_replay: str | None = None) -> None:
        """*requests* went to *session* as one input: *sent* (their joined text, kept under the
        first until its turn starts; None for an input that needs no keeping)."""
        body = (encode_inbound(sent, skill=skill, skill_revision=skill_revision, skill_replay=skill_replay)
                if sent is not None else None)
        with self._lock:
            self._conn.execute("UPDATE inbound SET session = ?, body = ? WHERE request = ?",
                               (session, body, requests[0]))
            self._conn.executemany("UPDATE inbound SET session = ?, body = NULL WHERE request = ?",
                                   [(session, request) for request in requests[1:]])

    def skill_revision(self, request: str) -> str:
        """Recover authorization for a queued skill. Older messages carry only the skill flag."""
        with self._lock:
            row = self._conn.execute("SELECT json_extract(body, '$._skill_revision') FROM inbound WHERE request=?",
                                     (request,)).fetchone()
        return row[0] if row and isinstance(row[0], str) else ""

    def skill_replay(self, request: str) -> str | None:
        """A queued retried skill turn's text as first sent (its inline shell is not run again); None for others."""
        with self._lock:
            row = self._conn.execute("SELECT json_extract(body, '$._skill_replay') FROM inbound WHERE request=?",
                                     (request,)).fetchone()
        return row[0] if row and isinstance(row[0], str) else None

    def received(self, request: str, session: str, platform: str, bot: str, chat: str) -> bool:
        """Is this the request this bot admitted in this chat and bound to this session?"""
        with self._lock:
            return self._conn.execute(
                "SELECT 1 FROM inbound WHERE request=? AND session=? AND platform=? AND bot=?"
                " AND json_extract(target,'$.chat_id')=?",
                (request, session, platform, bot, chat)).fetchone() is not None

    def rejected(self, session: str, request: str) -> bool:
        """A pre-start failure consumes this chat input once. A client-only turn has no matching row."""
        with self._lock:
            return self._conn.execute("UPDATE inbound SET body=NULL WHERE request=? AND session=? AND body IS NOT NULL",
                                      (request, session)).rowcount == 1

    def contributor(self, session: str, request: str) -> Sender | None:
        """The author of a message merged into another turn, if still known."""
        with self._lock:
            row = self._conn.execute("SELECT body FROM inbound WHERE session = ? AND request = ?",
                                     (session, request)).fetchone()
        if not row or not row[0]:
            return None
        try:
            return decode_inbound(row[0])[0].sender
        except (ValueError, TypeError, KeyError, AttributeError):
            return None  # an unreadable contribution cannot establish a single author

    def started(self, request: str) -> tuple[bool, Sender | None]:
        """Keep only the voice flag and requester for the lifetime of this turn."""
        with self._lock:
            row = self._conn.execute("SELECT body FROM inbound WHERE request = ?", (request,)).fetchone()
            if not row or not row[0]:
                return False, None
            self._conn.execute("UPDATE inbound SET body = NULL WHERE request = ?", (request,))
        message, _ = decode_inbound(row[0])
        return any(ref.kind is MediaKind.VOICE for ref in message.media), message.sender

    def unsent(self, max_age: Seconds = HOUR) -> list[tuple[str, str, str | None, Inbound, bool]]:
        """(platform, request, session, message, skill) of each kept message whose turn never began,
        oldest first; older than *max_age* seconds it is dropped (the user has moved on)."""
        wall, mono = epoch_seconds(time.time()), self._mono()
        with self._lock:
            rows = self._conn.execute("SELECT platform, request, session, body, admitted_at, admitted_mono, boot"
                                      " FROM inbound WHERE body IS NOT NULL ORDER BY rowid").fetchall()
            stale = [row[1] for row in rows if self._age(wall, mono, epoch_seconds(row[4]), row[5], row[6]) > max_age]
            self._conn.executemany("UPDATE inbound SET body = NULL WHERE request = ?", [(r,) for r in stale])
        return [(platform, request, session, *decode_inbound(body)) for platform, request, session, body, *_ in rows
                if request not in stale]

    def _age(self, wall: EpochSeconds, mono: float, admitted_at: EpochSeconds, admitted_mono: float | None,
             boot: str | None) -> Seconds:
        """Seconds since a row was admitted: on the monotonic clock when it was read in this boot
        (and, where the boot has no id, when that clock has not gone back), else on the wall."""
        if admitted_mono is not None and boot == self._boot and mono >= admitted_mono:
            return seconds(mono - admitted_mono)
        return seconds(wall - admitted_at)

    def source(self, request: str) -> PlatformMessageId | None:
        """The platform message id *request* came from."""
        with self._lock:
            row = self._conn.execute("SELECT message FROM inbound WHERE request = ?", (request,)).fetchone()
        return ids.platform_message_id(row[0]) if row else None

    def target(self, request: str) -> ReplyTarget | None:
        """Where the reply to *request* goes, if a platform message became it."""
        with self._lock:
            row = self._conn.execute("SELECT target FROM inbound WHERE request = ?", (request,)).fetchone()
        return decode_target(row[0]) if row else None

    def request(self, key: str, digest: str) -> tuple[bool, str | None] | None:
        """Admit an API request by its idempotency key: (new, stored result). None: the key was
        used for another body."""
        with self._lock:
            self._conn.execute("INSERT OR IGNORE INTO api_requests (key, digest, admitted_at) VALUES (?, ?, ?)",
                               (key, digest, time.time()))
            row = self._conn.execute("SELECT digest, result, admitted_at FROM api_requests WHERE key = ?",
                                     (key,)).fetchone()
        if row[0] != digest:
            return None
        return row[1] is None, row[1]

    def admit_request(self, key: str, digest: str, result: str) -> tuple[bool, str] | None:
        """Admit an API request and its result in one write (the run it starts is named before it starts, so a key is
        never seen without one): (new, the stored result). None: the key was used for another body, or closed."""
        with self._lock:
            new = self._conn.execute("INSERT OR IGNORE INTO api_requests (key, digest, result, admitted_at)"
                                     " VALUES (?, ?, ?, ?)", (key, digest, result, time.time())).rowcount == 1
            row = self._conn.execute("SELECT digest, result FROM api_requests WHERE key = ?", (key,)).fetchone()
        if row[0] != digest or row[1] is None:
            return None
        return new, row[1]

    def find_or_close(self, key: str) -> str | None:
        """The result a request admitted under *key* stored, else None after closing the key in the same write, so it
        never admits a request (main's run idempotency store `find_or_close`)."""
        with self._lock:
            self._conn.execute("INSERT OR IGNORE INTO api_requests (key, digest, admitted_at) VALUES (?, ?, ?)",
                               (key, _CLOSED, time.time()))
            row = self._conn.execute("SELECT digest, result FROM api_requests WHERE key = ?", (key,)).fetchone()
        return None if row[0] == _CLOSED else row[1]

    def admitted(self, prefix: str, results: tuple[str, ...]) -> tuple[str, str] | None:
        """(key, stored result) of the admission under *prefix* that stored one of *results*, if any (a run an
        earlier process of this gateway started under that key)."""
        pattern = prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        with self._lock:
            row = self._conn.execute("SELECT key, result FROM api_requests WHERE key LIKE ? ESCAPE '\\'"
                                     " AND result IN (SELECT value FROM json_each(?))",
                                     (pattern, json.dumps(results))).fetchone()
        return (row[0], row[1]) if row else None

    def settle_request(self, key: str, result: str) -> None:
        with self._lock:
            self._conn.execute("UPDATE api_requests SET result = ? WHERE key = ?", (result, key))

    def forget_request(self, key: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM api_requests WHERE key = ? AND result IS NULL", (key,))

    def keep_response(self, response_id: str, session: str, body: str) -> None:
        with self._lock:
            self._conn.execute("INSERT OR REPLACE INTO api_responses (id, session, body, created_at)"
                               " VALUES (?, ?, ?, ?)", (response_id, session, body, time.time()))

    def response(self, response_id: str) -> tuple[str, str] | None:
        with self._lock:
            row = self._conn.execute("SELECT session, body FROM api_responses WHERE id = ?", (response_id,)).fetchone()
        return (row[0], row[1]) if row else None

    def drop_response(self, response_id: str) -> bool:
        with self._lock:
            return self._conn.execute("DELETE FROM api_responses WHERE id = ?", (response_id,)).rowcount == 1

    def close(self) -> None:
        with self._lock:
            self._conn.close()
