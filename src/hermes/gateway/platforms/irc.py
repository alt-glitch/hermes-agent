"""IRC: one connection to one network, with asyncio streams and nothing else.

Configured by `IRC_SERVER` and `IRC_CHANNEL` (comma-separated for several), with `IRC_PORT` (6697),
`IRC_NICKNAME` (hermes-bot), `IRC_USE_TLS` (on), `IRC_SERVER_PASSWORD`, `IRC_NICKSERV_PASSWORD`,
`IRC_HOME_CHANNEL`; the same keys in the platform's block (`server`, `port`, `nickname`, `channel`,
`use_tls`, `server_password`, `nickserv_password`), the environment winning.

Connect: `PASS`, `NICK`, `USER`, then wait for the welcome (001; a taken nick becomes `nick_`,
`nick_1`, `nick_2`, ...), identify to NickServ, `JOIN`. In: `PRIVMSG` to us is a DM keyed by the
sender's nick; in a channel only a line starting `<our nick>:`, `<our nick>,` or `<our nick> ` is for
us (the address removed); `/me` arrives as `* nick text`; other CTCP and our own lines are ignored.
IRC has no message ids and never redelivers, so each line gets a fresh one. Out: Markdown reduced to
plain text the IRC way (links as `text (url)`, images as their URL), one `PRIVMSG` per non-empty
line, each cut to fit the 512-byte protocol line, 0.3 s apart (servers drop flooding clients).
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import ssl
import time
import uuid
from collections.abc import Sequence
from typing import TYPE_CHECKING

from hermes.core.scalars import parse_bool, parse_int
from hermes.core.secret import Secret
from hermes.gateway.adapter import Command, Fatal, Sink
from hermes.gateway.types import (
    AdapterCaps,
    ChatRef,
    ChatType,
    Identity,
    Inbound,
    MediaRef,
    Outbound,
    PlatformMessageId,
    ReplyTarget,
    Sender,
    SendResult,
    ids,
)

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.gateway.config import PlatformSettings

log = logging.getLogger("hermes.gateway.platforms.irc")

CAPS = AdapterCaps(max_len=4096)
LINE_GAP = 0.3
_RULES = tuple((re.compile(pattern), replacement) for pattern, replacement in (
    (r"\*\*(.+?)\*\*", r"\1"), (r"__(.+?)__", r"\1"), (r"\*(.+?)\*", r"\1"), (r"(?<!\w)_(.+?)_(?!\w)", r"\1"),
    (r"`(.+?)`", r"\1"), (r"```\w*\n?", ""), (r"!\[([^\]]*)\]\(([^)]+)\)", r"\2"),
    (r"\[([^\]]+)\]\(([^)]+)\)", r"\1 (\2)"),
))


def plain(text: str) -> str:
    for pattern, replacement in _RULES:
        text = pattern.sub(replacement, text)
    return text


def lines_for(text: str, target: str, limit: int = 450) -> list[str]:
    """The `PRIVMSG` payloads for *text*: each non-empty line, cut at most *limit* bytes (and what
    fits after `PRIVMSG <target> :` in a 510-byte line), at a space when one is in the last two thirds."""
    budget = min(limit, 510 - len(f"PRIVMSG {target} :".encode()) - 2)
    found: list[str] = []
    # A bare CR ends a protocol line as surely as LF: split on both so model text never becomes a command.
    for line in (line for line in re.split(r"\r\n|\r|\n", plain(text)) if line.strip()):
        while line:
            if len(line.encode()) <= budget:
                found.append(line)
                break
            cut = _fit(line, budget)
            space = line.rfind(" ", 0, cut)
            if space > cut // 3:
                cut = space
            found.append(line[:cut].rstrip())
            line = line[cut:].lstrip()
    return found or [""]


def _fit(line: str, budget: int) -> int:
    """The most characters of *line* whose UTF-8 form fits *budget* bytes."""
    low, high, best = 1, len(line), 0
    while low <= high:
        middle = (low + high) // 2
        if len(line[:middle].encode()) <= budget:
            best, low = middle, middle + 1
        else:
            high = middle - 1
    return max(best, 1)


def _parse(raw: str) -> tuple[str, str, list[str]]:
    """(prefix, command, params) of one protocol line."""
    prefix, trailing = "", None
    if raw.startswith(":"):
        prefix, _, raw = raw[1:].partition(" ")
    if " :" in raw:
        raw, trailing = raw.split(" :", 1)
    parts = raw.split()
    params = parts[1:]
    if trailing:
        params.append(trailing)
    return prefix, parts[0].upper() if parts else "", params


class IrcAdapter:
    caps = CAPS

    def __init__(self, server: str, port: int, *, tls: bool, nickname: str, channel: str,
                 password: Secret | None, nickserv: Secret | None, limit: int) -> None:
        self.server, self.port, self.tls = server, port, tls
        self.nickname = self.nick = nickname
        self.channel, self.password, self.nickserv, self.limit = channel, password, nickserv, limit
        self.reader: asyncio.StreamReader | None = None
        self.writer: asyncio.StreamWriter | None = None
        self._send_lock = asyncio.Lock()

    async def connect(self) -> Identity:
        await self.close()
        context = ssl.create_default_context() if self.tls else None
        self.reader, self.writer = await asyncio.wait_for(
            asyncio.open_connection(self.server, self.port, ssl=context), timeout=30.0)
        self.nick = self.nickname
        if self.password:
            await self._raw(f"PASS {self.password.reveal()}")
        await self._raw(f"NICK {self.nickname}")
        await self._raw(f"USER {self.nickname} 0 * :Hermes Agent")
        await asyncio.wait_for(self._registered(), timeout=30.0)
        if self.nickserv:
            await self._raw(f"PRIVMSG NickServ :IDENTIFY {self.nickserv.reveal()}")
            await asyncio.sleep(2)   # NickServ answers before the channel sees us identified
        await self._raw(f"JOIN {self.channel}")
        log.info("irc: connected to %s:%s as %s, joined %s", self.server, self.port, self.nick, self.channel)
        return Identity(f"{self.server}:{self.nickname}", self.nick)

    async def _registered(self) -> None:
        while (line := await self._line()) is not None:
            _prefix, command, params = _parse(line)
            if command == "001":
                self.nick = params[0] if params else self.nick
                return
            await self._control(command, params, _prefix)
        raise ConnectionError("the IRC server closed the connection during registration")

    async def _line(self) -> str | None:
        assert self.reader is not None
        raw = await self.reader.readline()
        return raw.decode("utf-8", errors="replace").rstrip("\r\n") if raw else None

    async def _control(self, command: str, params: list[str], prefix: str) -> None:
        if command == "PING":
            await self._raw(f"PONG :{params[0] if params else ''}")
        elif command == "433":   # nickname in use
            if suffix := re.search(r"_(\d+)$", self.nick):
                self.nick = f"{self.nickname.rstrip('_0123456789')}_{int(suffix.group(1)) + 1}"
            else:
                self.nick = self.nickname + ("_" if self.nick == self.nickname else "_1")
            await self._raw(f"NICK {self.nick}")
        elif command == "NICK" and params and prefix.split("!")[0].lower() == self.nick.lower():
            self.nick = params[0]

    async def listen(self, sink: Sink) -> None:
        while (line := await self._line()) is not None:
            prefix, command, params = _parse(line)
            if command == "PRIVMSG" and len(params) >= 2:
                inbound = self._inbound(prefix.split("!")[0], params[0], params[1])
                if inbound is not None:
                    await sink(inbound)
            else:
                await self._control(command, params, prefix)
        if self.writer is not None:
            raise ConnectionError("IRC connection closed unexpectedly")

    def _inbound(self, nick: str, target: str, text: str) -> Inbound | None:
        if nick.lower() == self.nick.lower():
            return None
        if text.startswith("\x01ACTION ") and text.endswith("\x01"):
            text = f"* {nick} {text[8:-1]}"
        if text.startswith("\x01"):
            return None
        channel = target.startswith(("#", "&"))
        addressed = True
        if channel:
            lowered = text.lower()
            for address in (f"{self.nick}:", f"{self.nick},", f"{self.nick} "):
                if lowered.startswith(address.lower()):
                    text = text[len(address):].strip()
                    break
            else:
                addressed = False
        chat = ChatRef("irc", ids.chat_id(target if channel else nick), ChatType.GROUP if channel else ChatType.DM,
                       name=target if channel else nick)
        return Inbound(chat=chat, sender=Sender(ids.user_id(nick), nick),
                       message_id=ids.platform_message_id(uuid.uuid4().hex), text=text, at=time.time(),
                       addressed=addressed)

    # --- out ---------------------------------------------------------------------------------

    def render(self, text: str) -> str:
        return plain(text)

    async def send(self, out: Outbound) -> SendResult:
        if out.file is not None:
            return SendResult.refused("IRC carries text only")
        if self.writer is None or self.writer.is_closing():
            return SendResult.refused("Not connected")
        target = out.target.chat.chat_id
        async with self._send_lock:
            for index, line in enumerate(lines_for(out.text, target, self.limit)):
                if index:
                    await asyncio.sleep(LINE_GAP)
                try:
                    await self._raw(f"PRIVMSG {target} :{line}")
                except (OSError, ConnectionError) as error:
                    return (SendResult.refused if index == 0 else SendResult.unknown)(str(error))
        return SendResult.ok(str(int(time.time() * 1000)))

    async def _raw(self, line: str) -> None:
        if self.writer is None or self.writer.is_closing():
            raise ConnectionError("not connected")
        self.writer.write((line + "\r\n").encode())
        await self.writer.drain()

    async def draft(self, target: ReplyTarget, draft: str, text: str) -> SendResult:
        return SendResult.refused("IRC has no drafts")

    async def edit(self, message_id: PlatformMessageId, out: Outbound) -> SendResult:
        return SendResult.refused("IRC lines cannot be edited")

    async def delete(self, chat: ChatRef, message_id: PlatformMessageId) -> bool:
        return False

    async def typing(self, chat: ChatRef) -> None:
        return None

    async def react(self, chat: ChatRef, message_id: PlatformMessageId, emoji: str | None) -> None:
        return None

    async def fetch(self, media: MediaRef, limit: int) -> bytes:
        raise LookupError("IRC carries no files")

    async def resolve(self, out: Outbound) -> SendResult:
        return SendResult.refused("not supported")

    async def register(self, commands: Sequence[Command]) -> None:
        return None

    async def close(self) -> None:
        writer, self.writer = self.writer, None
        if writer is not None and not writer.is_closing():
            with contextlib.suppress(Exception):
                writer.write(b"QUIT :Hermes Agent shutting down\r\n")
                await writer.drain()
                writer.close()
                await asyncio.wait_for(writer.wait_closed(), 2)


def create(settings: PlatformSettings, home: Home) -> IrcAdapter:
    extra = settings.extra

    def setting(env: str, key: str, default: str = "") -> str:
        return str(settings.env(env) or extra.get(key) or default).strip()

    server, channel = setting("IRC_SERVER", "server"), setting("IRC_CHANNEL", "channel")
    if not server or not channel:
        raise Fatal("IRC_SERVER and IRC_CHANNEL must be set")
    tls_env = settings.env("IRC_USE_TLS")
    tls = tls_env.strip().lower() in ("1", "true", "yes") if tls_env else parse_bool(extra.get("use_tls"), default=True)
    return IrcAdapter(server, parse_int(setting("IRC_PORT", "port", "6697"), 6697), tls=tls,
                      nickname=setting("IRC_NICKNAME", "nickname", "hermes-bot"), channel=channel,
                      password=settings.secret("IRC_SERVER_PASSWORD", "server_password"),
                      nickserv=settings.secret("IRC_NICKSERV_PASSWORD", "nickserv_password"),
                      limit=parse_int(extra.get("max_message_length"), 450, lo=16))
