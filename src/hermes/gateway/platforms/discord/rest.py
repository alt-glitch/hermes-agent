"""Discord's REST API through discord.py's HTTP client (`main` drove the same client), answered as a `Reply`.

`Bot` holds the one `discord.Client` of an adapter: its HTTP client serves `Rest`, its gateway serves `Socket`.
discord.py owns the protocol: the token, the rate-limit buckets and the waits a 429 names, and the retries of
an answer that never came. `Rest.call` hands back Discord's answer whatever its status, so the adapter reads
its own error shapes; a request that never reached Discord raises `NotSent`, one whose answer never came raises
`Lost`. `refusal` turns an error answer into what it means: a 429 carries Discord's `retry_after`, a 403 or an
unknown channel means the chat is gone for this bot. Attachments are fetched from Discord's CDN without the
token (`Cdn`).
"""

import asyncio
import json
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import aiohttp
import discord
import yarl
from discord.gateway import DiscordWebSocket
from discord.http import Route

from hermes.core import tls
from hermes.core.secret import Secret
from hermes.gateway.platforms.http_client import Files, Lost, NotSent, Reply
from hermes.gateway.types import SendResult, Wait

API = "https://discord.com/api/v10"
_GONE_CODES = frozenset({10003, 10004, 50001, 50007, 50083})   # unknown channel/guild, no access, DMs closed, archived
_LONGEST_WAIT = 3600.0   # a 429 asking for longer is answered as a refusal, never slept on (GD-12)
_FLAGS = {1: "guilds", 1 << 1: "members", 1 << 7: "voice_states", 1 << 9: "guild_messages", 1 << 12: "dm_messages",
          1 << 15: "message_content"}


@dataclass(frozen=True, slots=True)
class Refusal:
    """An error answer as Discord states it: HTTP status, JSON error code and message."""

    status: int
    code: int
    message: str
    retry_after: Wait | None

    def __str__(self) -> str:
        code = f" ({self.code})" if self.code else ""
        return f"HTTP {self.status}{code}: {self.message}"

    @property
    def gone(self) -> bool:
        return self.status == 403 or self.code in _GONE_CODES

    def result(self) -> SendResult:
        return SendResult.refused(str(self), retry_after=self.retry_after if self.status == 429 else None,
                                  gone=self.gone)


def refusal(reply: Reply) -> Refusal:
    """What an error answer says. A 429's wait: the body's `retry_after` (seconds, a float), else the
    `Retry-After` header, else the bucket's `X-RateLimit-Reset-After`; never more than an hour."""
    body = reply.json()
    body = body if isinstance(body, dict) else {}
    wait = None
    if reply.status == 429:
        wait = (Wait.parse(body.get("retry_after")) or Wait.parse(reply.headers.get("retry-after"))
                or Wait.parse(reply.headers.get("x-ratelimit-reset-after")))
    code = body.get("code")
    message = body.get("message")
    return Refusal(reply.status, code if isinstance(code, int) and not isinstance(code, bool) else 0,
                   str(message) if message else reply.text[:300], wait)


class Bot:
    """One bot's `discord.Client`, made and logged in on first use."""

    def __init__(self, token: Secret, intents: int, base: str = API, *, proxy: str | None = None) -> None:
        self.token = token
        self.intents = intents
        self.base = base.rstrip("/")
        self.proxy = proxy
        self._client: discord.Client | None = None
        self._lock = asyncio.Lock()

    async def client(self) -> discord.Client:
        """The logged-in client. Raises `discord.LoginFailure` for a token Discord refuses."""
        async with self._lock:
            if self._client is None:
                if self.base != API:   # a stand-in; discord.py has one base URL per process
                    Route.BASE = self.base
                flags = {name: True for bit, name in _FLAGS.items() if self.intents & bit}
                cached = discord.MemberCacheFlags.none()
                cached.voice = "voice_states" in flags   # who is in which voice channel (`/voice channel`)
                # the profile's CA bundle (SSL_CERT_FILE) for the API, the Gateway and voice servers, as every
                # other adapter's client trusts it
                connector = aiohttp.TCPConnector(ssl=tls.context(os.environ))
                client = discord.Client(intents=discord.Intents(**flags), proxy=self.proxy, enable_debug_events=True,
                                        connector=connector,
                                        max_messages=None, chunk_guilds_at_startup=False, member_cache_flags=cached,
                                        max_ratelimit_timeout=_LONGEST_WAIT)
                await client.login(self.token.reveal())
                if self.base != API:
                    # discord.py dials its built-in gateway address; a stand-in names its own, and the real
                    # Discord must never see a stand-in's token.
                    found = await client.http.request(Route("GET", "/gateway/bot"))
                    DiscordWebSocket.DEFAULT_GATEWAY = yarl.URL(str(found["url"]))
                self._client = client
            return self._client

    async def close(self) -> None:
        if self._client is not None:
            await self._client.close()
            self._client = None


class Rest:
    def __init__(self, bot: Bot) -> None:
        self.bot = bot
        self.cdn = Cdn(bot.proxy)   # attachment URLs: never send the token there

    async def call(self, method: str, path: str, *, body: Any = None, files: Files | None = None,
                   timeout: float | None = None) -> Reply:
        """Send one request (discord.py waits while its bucket is closed); the answer whatever its status.
        Raises `NotSent` (it never left) or `Lost` (it left and no answer came)."""
        try:
            client = await self.bot.client()
        except discord.LoginFailure as error:
            return Reply(401, {}, json.dumps({"code": 0, "message": str(error) or "Unauthorized"}).encode())
        except (discord.HTTPException, aiohttp.ClientError, OSError, TimeoutError) as error:
            raise NotSent(f"signing in to Discord failed: {error}") from error   # only the sign-in left
        options: dict[str, Any] = {}
        if files:
            form: list[dict[str, Any]] = [{"name": "payload_json", "value": json.dumps(body)}] if body is not None \
                else []
            form += [{"name": name, "value": data, "filename": filename, "content_type": kind}
                     for name, (filename, data, kind) in files.items()]
            options["form"] = form
        elif body is not None:
            options["json"] = body
        try:
            async with asyncio.timeout(timeout):
                data = await client.http.request(Route(method, path), **options)
        except discord.HTTPException as error:
            return _reply(error)
        except discord.RateLimited:   # a wait past `_LONGEST_WAIT`: the caller decides, capped
            body = {"message": "You are being rate limited.", "retry_after": _LONGEST_WAIT}
            return Reply(429, {}, json.dumps(body).encode())
        except aiohttp.ClientConnectorError as error:
            raise NotSent(str(error)) from error
        except (aiohttp.ClientError, OSError, TimeoutError) as error:
            raise Lost(str(error) or type(error).__name__) from error
        return Reply(200, {}, b"" if data in (None, "") else json.dumps(data).encode())


class Cdn:
    """Discord's CDN: attachment downloads, capped, without the bot's token."""

    def __init__(self, proxy: str | None) -> None:
        self.proxy = proxy

    async def download(self, url: str, limit: int) -> bytes:
        """A file's bytes, following redirects, refusing more than *limit* bytes (`ValueError`)."""
        connector = aiohttp.TCPConnector(ssl=tls.context(os.environ))
        try:
            async with aiohttp.ClientSession(connector=connector) as session, session.get(
                    url, proxy=self.proxy, timeout=aiohttp.ClientTimeout(total=60.0)) as reply:
                if not 200 <= reply.status < 300:
                    raise Lost(f"download failed: HTTP {reply.status}")
                data = await reply.content.read(limit + 1)
        except aiohttp.ClientConnectorError as error:
            raise NotSent(str(error)) from error
        except (aiohttp.ClientError, TimeoutError) as error:
            raise Lost(str(error) or type(error).__name__) from error
        if len(data) > limit:
            raise ValueError(f"the file is larger than {limit} bytes")
        return data


def _reply(error: discord.HTTPException) -> Reply:
    """A refused request as the answer Discord gave: its status, headers and error body."""
    response = error.response
    headers: Mapping[str, str] = {str(k).lower(): str(v) for k, v in getattr(response, "headers", {}).items()}
    body: dict[str, Any] = {"code": error.code, "message": _message(error.text)}
    retry_after = getattr(error, "retry_after", None)
    if retry_after is not None:
        body["retry_after"] = retry_after
    return Reply(int(error.status), headers, json.dumps(body).encode())


def _message(text: str) -> str:
    # discord.py appends the per-field errors after a newline; the first line is Discord's message.
    return re.split(r"\n", text or "", maxsplit=1)[0]
