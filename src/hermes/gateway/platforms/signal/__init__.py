"""Signal through a signal-cli daemon in HTTP mode, over httpx.

Configured by `SIGNAL_HTTP_URL` (the daemon, e.g. `http://127.0.0.1:8080`, started with
`signal-cli --account <number> daemon --http 127.0.0.1:8080`) and `SIGNAL_ACCOUNT` (the bot's number,
E.164); the block's `http_url`/`account` when the variables are unset, as `main` seeded them. Also
read: `SIGNAL_GROUP_ALLOWED_USERS` (group ids the bot answers in; unset = none, `*` = every group),
`require_mention`/`SIGNAL_REQUIRE_MENTION` (in groups, only messages that @mention the bot) and
`SIGNAL_REACTIONS` (`false` turns reactions off). `SIGNAL_ALLOWED_USERS` and the rest of access are
the gateway's.

In: `GET /api/v1/events?account=<number>`, server-sent events, one envelope per `data:` line
(`inbound` decides what is a message); signal-cli sends a keepalive comment about every 15 s, so a
stream silent for two minutes is dropped and opened again. Signal has no acknowledgement: an
envelope signal-cli streamed is not streamed again. Out: JSON-RPC 2.0 on `POST /api/v1/rpc`:
`send` (text with style ranges, `markup`; files by local path, the daemon reads them),
`sendTyping`, `sendReaction`, `getAttachment`, `listContacts` (a DM to a phone number goes to the
contact's service id when Signal knows one). A message is at most 8,000 UTF-16 units; sent messages
cannot be edited here (as on `main`). signal-cli's rate limit (code -5, `RATE_LIMIT_FAILURE`,
"Retry after N seconds") is a wait; an unregistered recipient or a group the bot left is gone.
"""

import asyncio
import base64
import binascii
import itertools
import json
import logging
import os
import re
import time
import urllib.parse
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from hermes.core.scalars import parse_bool
from hermes.gateway.adapter import Command, Fatal, Sink
from hermes.gateway.platforms.http_client import Lost, NotSent, Reply, Web, write
from hermes.gateway.platforms.signal.inbound import MAX_FILE, Memory, Policy, as_map, translate
from hermes.gateway.platforms.signal.markup import plain, to_signal
from hermes.gateway.types import (
    AdapterCaps,
    ChatRef,
    Identity,
    ImageLinks,
    Length,
    MediaKind,
    MediaRef,
    Outbound,
    OutFile,
    OutPictures,
    PlatformMessageId,
    ReplyTarget,
    SendResult,
    Wait,
)

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.gateway.config import PlatformSettings

log = logging.getLogger("hermes.gateway.platforms.signal")

MAX_LEN = 8000
STALL = 120.0
RATE_LIMITED = -5          # signal-cli's JSON-RPC code for Signal's rate limit
DEFAULT_WAIT = Wait(4.0)   # one attachment token, when signal-cli names no wait
PICTURES = 32   # attachments one message carries (Signal's clients; `main`'s chunk)
CAPS = AdapterCaps(max_len=MAX_LEN, length=Length.UTF16, typing=True, typing_every=2.0, reactions=True,
                   files=frozenset({MediaKind.IMAGE, MediaKind.VOICE, MediaKind.AUDIO, MediaKind.VIDEO,
                                    MediaKind.DOCUMENT}), image_links=ImageLinks.FILE, pictures=PICTURES)
_RETRY_AFTER = re.compile(r"Retry after (\d+(?:\.\d+)?)\s*second", re.IGNORECASE)
_GONE = ("unregistered user", "not a member", "group not found", "invalid group id")


def redact(number: str) -> str:
    """A phone number as logs show it (`+155****4567`), as `main` redacted them."""
    if not number.startswith("+") or len(number) < 8:
        return number
    return number[:4] + "****" + number[-4:]


class SignalAdapter:
    caps = CAPS

    def __init__(self, web: Web, policy: Policy, *, reactions: bool) -> None:
        self.web = web
        self.policy = policy
        self.account = policy.account
        self.reactions = reactions
        self.memory = Memory()
        self._ids = itertools.count(1)
        self._contacts = asyncio.Lock()
        self._closed = asyncio.Event()

    async def connect(self) -> Identity:
        self._closed.clear()
        try:
            reply = await self.web.request("GET", "/api/v1/check", timeout=10.0)
        except (NotSent, Lost) as error:
            raise ConnectionError(f"cannot reach signal-cli at {self.web.base}: {error}") from None
        if not reply.ok:
            raise ConnectionError(f"signal-cli health check failed (status {reply.status})")
        accounts = await self._call("listAccounts", {}, timeout=10.0)
        numbers = [a.get("number") for a in accounts if isinstance(a, Mapping)] if isinstance(accounts, list) else []
        if numbers and self.account not in numbers:
            raise Fatal(f"Signal account {redact(self.account)} is not registered with the signal-cli daemon at "
                        f"{self.web.base} (it serves {', '.join(redact(str(n)) for n in numbers)}). Check "
                        "SIGNAL_ACCOUNT.")
        return Identity(self.account, redact(self.account))

    async def listen(self, sink: Sink) -> None:
        reading = asyncio.ensure_future(self._read(sink))
        closed = asyncio.ensure_future(self._closed.wait())
        done, _ = await asyncio.wait({reading, closed}, return_when=asyncio.FIRST_COMPLETED)
        if closed in done:
            reading.cancel()
            return
        closed.cancel()
        reading.result()
        raise ConnectionError("the signal-cli event stream ended")

    async def _read(self, sink: Sink) -> None:
        path = f"/api/v1/events?account={urllib.parse.quote(self.account, safe='')}"
        log.info("Signal: listening to %s for %s", self.web.base, redact(self.account))
        async for line in self.web.lines("GET", path, headers={"Accept": "text/event-stream"}, timeout=STALL):
            if not line.startswith("data:") or not (data := line[5:].strip()):
                continue
            try:
                event = json.loads(data)
                inbound = translate(event, self.policy, self.memory) if isinstance(event, dict) else None
            except Exception:
                log.exception("Signal: could not read an envelope: %s", data[:100])
                continue
            if inbound is not None:
                await sink(inbound)

    # --- JSON-RPC ----------------------------------------------------------------------------

    def _payload(self, method: str, params: Mapping[str, Any]) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "method": method, "params": dict(params),
                "id": f"{method}_{int(time.time() * 1000)}_{next(self._ids)}"}

    async def _call(self, method: str, params: Mapping[str, Any], *, timeout: float = 30.0) -> Any:
        """A call whose failure is only logged (lookups, typing): its result, or None."""
        try:
            reply = await self.web.request("POST", "/api/v1/rpc", json_body=self._payload(method, params),
                                           timeout=timeout)
        except (NotSent, Lost) as error:
            log.debug("Signal RPC %s failed: %s", method, error)
            return None
        body = reply.json() if reply.ok else None
        if not isinstance(body, dict) or "error" in body:
            log.debug("Signal RPC %s answered %s: %s", method, reply.status, reply.text[:200])
            return None
        return body.get("result")

    async def _target(self, chat: ChatRef, params: dict[str, Any], *, resolve: bool = True) -> dict[str, Any]:
        if chat.chat_id.startswith("group:"):
            params["groupId"] = chat.chat_id[6:]
        else:
            params["recipient"] = [await self._recipient(chat.chat_id) if resolve else chat.chat_id]
        return params

    async def _recipient(self, chat_id: str) -> str:
        """A phone number as the contact's service id, which signal-cli prefers, when known."""
        if not (chat_id.startswith("+") and chat_id[1:].isdigit() and 7 <= len(chat_id) - 1 <= 15):
            return chat_id
        if known := self.memory.uuid_of.get(chat_id):
            return known
        async with self._contacts:
            if chat_id not in self.memory.uuid_of:
                contacts = await self._call("listContacts", {"account": self.account, "allRecipients": True})
                for contact in contacts if isinstance(contacts, list) else ():
                    if isinstance(contact, Mapping) and contact.get("number"):
                        self.memory.learn(str(contact["number"]), _service_id(contact))
        return self.memory.uuid_of.get(chat_id, chat_id)

    async def _send(self, params: dict[str, Any], *, timeout: float) -> SendResult:
        answer = await write(self.web.request("POST", "/api/v1/rpc", json_body=self._payload("send", params),
                                              timeout=timeout))
        if not isinstance(answer, Reply):
            return answer
        if not answer.ok:
            return answer.refused()
        body = answer.json()
        if not isinstance(body, dict):
            return SendResult.refused(f"signal-cli answered {answer.text[:200]!r}")
        if isinstance(body.get("error"), dict | str):
            return _refusal(body["error"])
        result = as_map(body.get("result"))
        failed = _failure(result.get("results"))
        if failed is not None:
            return failed
        self.memory.sent_one(result.get("timestamp"))
        return SendResult.ok(str(result["timestamp"]) if result.get("timestamp") else None)

    # --- out ---------------------------------------------------------------------------------

    def render(self, text: str) -> str:
        return plain(text)

    async def send(self, out: Outbound) -> SendResult:
        chat = out.target.chat
        await self._stop_typing(chat)
        if out.file is not None:
            return await self._send_file(out, (out.file,))
        if isinstance(out.native, OutPictures):
            return await self._send_file(out, tuple(i for i in out.native.items if isinstance(i, OutFile)))
        text, styles = to_signal(out.text)
        if not text.strip():
            return SendResult.ok(None)
        params = await self._target(chat, {"account": self.account, "message": text})
        if len(styles) == 1:
            params["textStyle"] = styles[0]
        elif styles:
            params["textStyles"] = styles
        return await self._send(params, timeout=30.0)

    async def _send_file(self, out: Outbound, files: tuple[OutFile, ...]) -> SendResult:
        """*files* as one message (signal-cli's `attachments`), its text every caption. A file that is gone
        or too large is left out of a group, as `main` skipped it; a lone one is refused."""
        paths: list[str] = []
        for file in files:
            try:
                size = os.path.getsize(file.path)
            except OSError:
                log.warning("signal: %s is gone", file.path)
                continue
            if size > MAX_FILE:
                log.warning("signal: %s is too large (%d bytes)", file.path, size)
                continue
            paths.append(os.path.abspath(file.path))
        if not paths:
            return SendResult.refused("File not found or too large: " + ", ".join(f.path for f in files))
        caption = "\n".join(file.caption for file in files if file.caption)
        params = await self._target(out.target.chat, {"account": self.account, "message": caption,
                                                      "attachments": paths})
        return await self._send(params, timeout=max(60.0, 5.0 * len(paths)))   # signal-cli uploads in the call

    async def _stop_typing(self, chat: ChatRef) -> None:
        """Clear the indicator now rather than when the recipient's client times it out."""
        params = await self._target(chat, {"account": self.account, "stop": True})
        await self._call("sendTyping", params, timeout=5.0)

    async def typing(self, chat: ChatRef) -> None:
        await self._call("sendTyping", await self._target(chat, {"account": self.account}), timeout=10.0)

    async def react(self, chat: ChatRef, message_id: PlatformMessageId, emoji: str | None) -> None:
        author = self.memory.authors.get(message_id) or (None if chat.chat_id.startswith("group:") else chat.chat_id)
        if not self.reactions or not author or not message_id.isdigit():
            return
        params: dict[str, Any] = {"account": self.account, "emoji": emoji or "", "targetAuthor": author,
                                  "targetTimestamp": int(message_id)}
        if emoji is None:
            params["remove"] = True
        await self._call("sendReaction", await self._target(chat, params, resolve=False))

    async def fetch(self, media: MediaRef, limit: int) -> bytes:
        if media.size is not None and media.size > limit:
            raise ValueError(f"the file is larger than {limit} bytes")
        reply = await self.web.request("POST", "/api/v1/rpc", timeout=60.0, json_body=self._payload(
            "getAttachment", {"account": self.account, "id": media.ref}))
        body = reply.json() if reply.ok else None
        result = body.get("result") if isinstance(body, dict) else None
        encoded = result.get("data") if isinstance(result, dict) else result
        if not isinstance(encoded, str) or not encoded:
            raise Lost(f"attachment {media.ref}: {reply.status} {reply.text[:200]}")
        try:
            data = base64.b64decode(encoded)
        except (ValueError, binascii.Error) as error:
            raise Lost(f"attachment {media.ref}: {error}") from None
        if len(data) > limit:
            raise ValueError(f"the file is larger than {limit} bytes")
        return data

    async def draft(self, target: ReplyTarget, draft: str, text: str) -> SendResult:
        return SendResult.refused("Signal shows no drafts")

    async def edit(self, message_id: PlatformMessageId, out: Outbound) -> SendResult:
        return SendResult.refused("Signal messages are not edited here")

    async def delete(self, chat: ChatRef, message_id: PlatformMessageId) -> bool:
        return False

    async def resolve(self, out: Outbound) -> SendResult:
        return SendResult.refused("signal-cli cannot look a message up by key")

    async def register(self, commands: Sequence[Command]) -> None:
        return None

    async def close(self) -> None:
        self._closed.set()
        await self.web.aclose()


def _service_id(contact: Mapping[str, Any]) -> str | None:
    profile = as_map(contact.get("profile"))
    found = contact.get("uuid") or contact.get("serviceId") or profile.get("serviceId") or profile.get("uuid")
    return str(found) if found else None


def _results(error: Mapping[str, Any]) -> list[Any]:
    results = as_map(as_map(error.get("data")).get("response")).get("results")
    return results if isinstance(results, list) else []


def _refusal(error: Any) -> SendResult:
    """A JSON-RPC error as a refused write: Signal's rate limit is a wait (the largest wait any
    recipient was given, else the one the message names); an unregistered user or a group the bot
    is not in is gone."""
    message = str(error.get("message", "")) if isinstance(error, Mapping) else str(error)
    results = _results(error) if isinstance(error, Mapping) else []
    lowered = message.lower()
    limited = ((isinstance(error, Mapping) and error.get("code") == RATE_LIMITED) or "[429]" in message
               or any(s in lowered for s in ("ratelimit", "retrylaterexception", "retry after"))
               or any(isinstance(r, Mapping) and r.get("type") == "RATE_LIMIT_FAILURE" for r in results))
    if limited:
        waits = [w for r in results if isinstance(r, Mapping) and (w := Wait.parse(r.get("retryAfterSeconds")))]
        named = _RETRY_AFTER.search(message)
        wait = max(waits, key=lambda w: w.seconds) if waits else Wait.parse(named.group(1)) if named else None
        return SendResult.refused(f"Signal rate limit: {message}", retry_after=wait or DEFAULT_WAIT)
    gone = (any(isinstance(r, Mapping) and r.get("type") == "UNREGISTERED_FAILURE" for r in results)
            or any(s in lowered for s in _GONE))
    return SendResult.refused(f"Signal RPC error: {message}", gone=gone)


def _failure(results: Any) -> SendResult | None:
    """The first recipient a `send` result says was not reached, as a refusal (None: all were)."""
    for result in results if isinstance(results, list) else ():
        if not isinstance(result, Mapping):
            continue
        kind = result.get("type")
        if kind == "RATE_LIMIT_FAILURE":
            return SendResult.refused("Rate limit exceeded for recipient",
                                      retry_after=Wait.parse(result.get("retryAfterSeconds")) or DEFAULT_WAIT)
        if kind and kind != "SUCCESS":
            return SendResult.refused(str(kind), gone=kind == "UNREGISTERED_FAILURE")
        if "success" in result and not result.get("success"):
            return SendResult.refused(str(result.get("failure") or "Recipient delivery failed"))
    return None


def _setting(settings: PlatformSettings, key: str, env: str) -> str:
    return (settings.env(env) or str(settings.extra.get(key) or "")).strip()


def create(settings: PlatformSettings, home: Home) -> SignalAdapter:
    url = _setting(settings, "http_url", "SIGNAL_HTTP_URL") or "http://127.0.0.1:8080"
    account = _setting(settings, "account", "SIGNAL_ACCOUNT")
    if not account:
        raise Fatal("Signal: SIGNAL_HTTP_URL and SIGNAL_ACCOUNT are required")
    raw = settings.extra.get("require_mention")
    mention = (parse_bool(raw, default=False) if raw is not None
               else parse_bool(settings.env("SIGNAL_REQUIRE_MENTION"), default=False))
    groups = frozenset(g.strip() for g in (settings.env("SIGNAL_GROUP_ALLOWED_USERS") or "").split(",") if g.strip())
    reactions = (settings.env("SIGNAL_REACTIONS") or "true").strip().lower() not in ("false", "0", "no")
    log.info("Signal adapter: url=%s account=%s groups=%s", url, redact(account), "enabled" if groups else "disabled")
    return SignalAdapter(Web(url.rstrip("/"), timeout=30.0), Policy(account, groups, mention),
                         reactions=reactions)
