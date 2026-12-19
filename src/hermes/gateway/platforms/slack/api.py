"""Slack's Web API through slack_sdk's `AsyncWebClient`, as `main` called it: one method call, one answer.

One client per token (several workspaces), pointed at `base` (Slack, or a stand-in), with TLS from
`hermes.core.tls` and the adapter's proxy. A method Slack refuses raises `SlackError` with its code and, for
`ratelimited` (HTTP 429), the `Retry-After` wait. A request that never left raises `NotSent`, one whose answer
never came raises `Lost`. The SDK's own retries are off: whether a write may be sent again is the adapter's call.

Files: an upload is `files_upload_v2` (the SDK's three steps); a download sends the bot token only to Slack's
file hosts (or the configured API host), never to a host a redirect names (the token would leak), so it follows
redirects itself over aiohttp. A slash command's `response_url` is a plain POST over aiohttp.
"""

import asyncio
import json
import os
import re
import urllib.parse
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import aiohttp
from slack_sdk.errors import SlackApiError
from slack_sdk.web.async_client import AsyncWebClient

from hermes.core import tls
from hermes.core.secret import Secret
from hermes.gateway.platforms.http_client import Lost, NotSent
from hermes.gateway.types import Wait

_FILE_HOSTS = (".slack.com", ".slack-files.com")
_FILE_ROOTS = frozenset({"files-pri", "files-tmb"})
_REDIRECTS = 3

# The chat can never be written again by this bot: it is gone, archived, or the bot was removed.
GONE = frozenset({"channel_not_found", "not_in_channel", "is_archived", "channel_is_archived", "user_not_found",
                  "cannot_dm_bot", "user_disabled", "team_access_not_granted"})
# The credentials are wrong for good: retrying cannot help until the user changes them.
REJECTED = frozenset({"invalid_auth", "not_authed", "token_revoked", "token_expired", "account_inactive",
                      "not_allowed_token_type", "missing_scope", "no_permission", "invalid_token"})


@dataclass(frozen=True, slots=True)
class SlackError(Exception):
    """Slack refused a call: its error code (`ratelimited` for HTTP 429) and its wait hint."""

    method: str
    code: str
    retry_after: Wait | None = None

    def __str__(self) -> str:
        return f"{self.method}: {self.code}"


class Api:
    """Calls to one Slack deployment (`https://slack.com/api`, or a stand-in)."""

    def __init__(self, base: str, *, proxy: str | None = None) -> None:
        self.base = base.rstrip("/") + "/"
        self.proxy = proxy
        self.host = (urllib.parse.urlsplit(base).hostname or "").lower()
        self._clients: dict[str, AsyncWebClient] = {}

    def client(self, token: Secret) -> AsyncWebClient:
        """The SDK's client for *token*, made on first use."""
        found = self._clients.get(token.reveal())
        if found is None:
            found = self._clients[token.reveal()] = AsyncWebClient(
                token=token.reveal(), base_url=self.base, proxy=self.proxy, ssl=tls.context(os.environ), timeout=30,
                retry_handlers=[])
        return found

    async def call(self, method: str, token: Secret, args: Mapping[str, Any] | None = None, *,
                   timeout: float | None = None) -> dict[str, Any]:
        reply = await self._sdk(method, self.client(token).api_call(method, data=_form(args or {})), timeout)
        return dict(reply.data) if isinstance(reply.data, dict) else {}

    async def upload(self, token: Secret, *, files: Sequence[tuple[str, bytes]], channel: str, thread_ts: str | None,
                     comment: str | None) -> dict[str, Any]:
        """*files* (name, bytes) shared to *channel* (in *thread_ts*) as one message with *comment* as its text."""
        upload = self.client(token).files_upload_v2(
            file_uploads=[{"filename": name, "title": name, "content": data} for name, data in files],
            channel=channel, thread_ts=thread_ts, initial_comment=comment)
        reply = await self._sdk("files.upload", upload, 120.0)
        return dict(reply.data) if isinstance(reply.data, dict) else {}

    async def respond(self, url: str, body: Mapping[str, Any]) -> int:
        """POST *body* as JSON to a slash command's `response_url`; its HTTP status."""
        try:
            async with self._session() as session, session.post(
                    url, data=json.dumps(body, ensure_ascii=False).encode(), proxy=self.proxy,
                    headers={"Content-Type": "application/json"}, timeout=aiohttp.ClientTimeout(total=10.0)) as reply:
                await reply.read()
                return reply.status
        except aiohttp.ClientConnectorError as error:
            raise NotSent(str(error)) from error
        except (aiohttp.ClientError, TimeoutError) as error:
            raise Lost(str(error) or type(error).__name__) from error

    async def download(self, url: str, token: Secret, limit: int) -> bytes:
        """A file's bytes, the token sent only to file hosts; Slack's HTML sign-in page is an error."""
        async with self._session() as session:
            for _ in range(_REDIRECTS + 1):
                if not self._file_url(url):
                    raise ValueError("refusing to send the bot token to a host that is not Slack's file host")
                try:
                    async with session.get(url, headers={"Authorization": f"Bearer {token.reveal()}"}, proxy=self.proxy,
                                           allow_redirects=False,
                                           timeout=aiohttp.ClientTimeout(total=60.0)) as reply:
                        location = reply.headers.get("location")
                        if reply.status in (301, 302, 303, 307, 308) and location:
                            url = urllib.parse.urljoin(url, location)
                            continue
                        if not 200 <= reply.status < 300:
                            raise Lost(f"download failed: HTTP {reply.status}")
                        if "text/html" in reply.headers.get("content-type", ""):
                            raise ValueError("Slack answered with a sign-in page instead of the file; check the bot's "
                                             "files:read scope and the file's permissions")
                        body = await reply.content.read(limit + 1)
                        if len(body) > limit:
                            raise ValueError(f"the file is larger than {limit} bytes")
                        return body
                except aiohttp.ClientConnectorError as error:
                    raise NotSent(str(error)) from error
                except (aiohttp.ClientError, TimeoutError) as error:
                    raise Lost(str(error) or type(error).__name__) from error
        raise ValueError("too many redirects downloading a Slack file")

    def _session(self) -> aiohttp.ClientSession:
        return aiohttp.ClientSession(connector=aiohttp.TCPConnector(ssl=tls.context(os.environ)))

    async def _sdk(self, method: str, call: Any, timeout: float | None) -> Any:
        """Await one SDK call, its failures told apart as the adapter needs them."""
        try:
            async with asyncio.timeout(timeout):
                return await call
        except SlackApiError as error:
            response = error.response
            data = response.data if isinstance(response.data, dict) else {}
            wait = _wait(response.headers)
            if response.status_code == 429:
                raise SlackError(method, "ratelimited", wait or Wait.parse(1)) from None
            code = str(data.get("error") or f"http_{response.status_code}")
            raise SlackError(method, code, wait if code == "ratelimited" else None) from None
        except aiohttp.ClientConnectorError as error:
            raise NotSent(str(error)) from error
        except (aiohttp.ClientError, TimeoutError) as error:
            raise Lost(str(error) or type(error).__name__) from error

    def _file_url(self, url: str) -> bool:
        """An `https` Slack host with a `files-pri`/`files-tmb` path read as Slack reads it
        (decoded, `\\` as `/`, `;params` dropped, no dot segments), or any path on the configured
        API host when that is not Slack's (a stand-in or a proxy the user set)."""
        parts = urllib.parse.urlsplit(url)
        host = (parts.hostname or "").lower().rstrip(".")
        if host and host == self.host and not host.endswith(_FILE_HOSTS):
            return True
        if parts.scheme != "https" or not (host in ("slack.com", "slack-files.com") or host.endswith(_FILE_HOSTS)):
            return False
        path = re.sub(r"[/\\]+", "/", urllib.parse.unquote(parts.path))
        root, _, rest = path.lstrip("/").partition("/")
        segments = re.sub(r";[^/]*", "", rest).split("/")
        return root in _FILE_ROOTS and any(segments) and not {".", ".."} & set(segments)


def _wait(headers: Mapping[str, Any]) -> Wait | None:
    return Wait.parse(next((v for k, v in headers.items() if k.lower() == "retry-after"), None))


def _form(args: Mapping[str, Any]) -> dict[str, str]:
    out: dict[str, str] = {}
    for key, value in args.items():
        if value is None:
            continue
        if isinstance(value, bool):
            out[key] = "true" if value else "false"
        elif isinstance(value, str | int | float):
            out[key] = str(value)
        else:
            out[key] = json.dumps(value, ensure_ascii=False)
    return out
