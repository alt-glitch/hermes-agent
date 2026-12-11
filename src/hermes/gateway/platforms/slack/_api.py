"""Slack's Web API over HTTPS with the standard library (`_web.Web`): one method call, one answer.

Every method is a `POST <base>/<method>` with the token as a Bearer header and the arguments as a
form (objects JSON-encoded, as Slack takes them). Slack answers HTTP 200 with `{"ok": false,
"error": "<code>"}` for most failures and HTTP 429 with a `Retry-After` header when rate limited;
both raise `SlackError` carrying the code and the wait. A request that never left raises
`NotSent`, one whose answer never came raises `Lost` (from `_web`).

Files: an upload is three steps (`files.getUploadURLExternal`, the bytes POSTed to the URL it
returns, `files.completeUploadExternal`); a download sends the bot token only to Slack's file
hosts (or the configured API host), never to a host a redirect names (the token would leak).
"""
from __future__ import annotations

import json
import re
import urllib.parse
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from hermes.core.secret import Secret
from hermes.gateway.platforms._web import Lost, Web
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
        self.web = Web(base, proxy=proxy, timeout=30.0)
        self.host = (urllib.parse.urlsplit(base).hostname or "").lower()

    async def call(self, method: str, token: Secret, args: Mapping[str, Any] | None = None, *,
                   timeout: float | None = None) -> dict[str, Any]:
        reply = await self.web.request("POST", f"/{method}", form=_form(args or {}), timeout=timeout,
                                       headers={"Authorization": f"Bearer {token.reveal()}"})
        body = reply.json()
        if reply.status == 429:
            raise SlackError(method, "ratelimited", reply.retry_after or Wait.parse(1))
        if not isinstance(body, dict):
            raise SlackError(method, f"http_{reply.status}", reply.retry_after)
        if not body.get("ok"):
            code = str(body.get("error") or f"http_{reply.status}")
            raise SlackError(method, code, reply.retry_after if code == "ratelimited" else None)
        return body

    async def upload(self, token: Secret, *, filename: str, data: bytes, channel: str, thread_ts: str | None,
                     comment: str | None) -> dict[str, Any]:
        """One file shared to *channel* (in *thread_ts*) with *comment* as its message."""
        slot = await self.call("files.getUploadURLExternal", token, {"filename": filename, "length": len(data)})
        sent = await self.web.request("POST", str(slot["upload_url"]), body=data, timeout=120.0,
                                      content_type="application/octet-stream")
        if not sent.ok:
            raise SlackError("files.upload", f"http_{sent.status}", sent.retry_after if sent.status == 429 else None)
        done: dict[str, Any] = {"files": [{"id": slot["file_id"], "title": filename}], "channel_id": channel}
        if thread_ts:
            done["thread_ts"] = thread_ts
        if comment:
            done["initial_comment"] = comment
        return await self.call("files.completeUploadExternal", token, done)

    async def download(self, url: str, token: Secret, limit: int) -> bytes:
        """A file's bytes, the token sent only to file hosts; Slack's HTML sign-in page is an error."""
        for _ in range(_REDIRECTS + 1):
            if not self._file_url(url):
                raise ValueError("refusing to send the bot token to a host that is not Slack's file host")
            reply = await self.web.request("GET", url, headers={"Authorization": f"Bearer {token.reveal()}"},
                                           limit=limit, timeout=60.0)
            location = reply.headers.get("location")
            if reply.status in (301, 302, 303, 307, 308) and location:
                url = urllib.parse.urljoin(url, location)
                continue
            if not reply.ok:
                raise Lost(f"download failed: HTTP {reply.status}")
            if "text/html" in reply.headers.get("content-type", ""):
                raise ValueError("Slack answered with a sign-in page instead of the file; check the bot's files:read "
                                 "scope and the file's permissions")
            return reply.body
        raise ValueError("too many redirects downloading a Slack file")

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
