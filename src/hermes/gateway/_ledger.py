"""The gateway's durable ledger: `<home>/gateway/ledger.db`, one file per profile.

`inbound` admits each platform message once (`formal/gateway_delivery/InboundDedupeNew.tla`): the
row keyed by (platform, bot, chat, message, edit) is inserted before the adapter acknowledges the
message, and an insert that hits the key ends there, whatever the row's state, so a redelivery
after a reconnect, an adapter swap or a restart never acts twice and never waits on the first
(GD-04, GD-11). The row also carries the request id the message became and the `ReplyTarget`
its writes go to, so a turn that runs after a restart still answers in the right chat and thread.

A reply's outbound write log is not here: a reply in flight when the process dies is not
resumed (its turn's outcome is unknown), so the log lives with the reply in memory (`_egress`).

Rows older than `KEEP_DAYS` are pruned at open; platforms redeliver within minutes, not weeks.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path

from hermes.gateway.types import ChatRef, ChatType, ReplyTarget

KEEP_DAYS = 14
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
    return json.dumps({"platform": chat.platform, "chat_id": chat.chat_id, "chat_type": chat.chat_type.value,
                       "thread_id": chat.thread_id, "scope_id": chat.scope_id, "name": chat.name,
                       "reply_to": target.reply_to}, separators=(",", ":"))


def decode_target(raw: str) -> ReplyTarget:
    data = json.loads(raw)
    chat = ChatRef(platform=data["platform"], chat_id=data["chat_id"], chat_type=ChatType(data["chat_type"]),
                   thread_id=data.get("thread_id"), scope_id=data.get("scope_id"), name=data.get("name"))
    return ReplyTarget(chat, data.get("reply_to"))


class Ledger:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(path, timeout=10, isolation_level=None, check_same_thread=False)
        self._lock = threading.Lock()
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=wal")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.executescript(_SCHEMA)
            cutoff = time.time() - KEEP_DAYS * 86400
            self._conn.execute("DELETE FROM inbound WHERE admitted_at < ?", (cutoff,))
            self._conn.execute("DELETE FROM api_requests WHERE admitted_at < ?", (time.time() - 86400,))

    @classmethod
    def at_home(cls, home_path: Path) -> Ledger:
        return cls(home_path / "gateway" / "ledger.db")

    def admit(self, platform: str, bot: str, chat: str, message: str, edit: int, target: ReplyTarget) -> str | None:
        """The request id this message becomes, or None when it was admitted before."""
        request = uuid.uuid4().hex
        with self._lock:
            cursor = self._conn.execute(
                "INSERT OR IGNORE INTO inbound (platform, bot, chat, message, edit, request, target, admitted_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (platform, bot, chat, message, edit, request, encode_target(target), time.time()))
        return request if cursor.rowcount == 1 else None

    def bind(self, request: str, session: str) -> None:
        with self._lock:
            self._conn.execute("UPDATE inbound SET session = ? WHERE request = ?", (session, request))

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
