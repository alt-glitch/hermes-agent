"""A chat as a slash-command host (`hermes.slash.Host`): the commands the gateway does not answer
itself (`inbound.chat_commands`) run here, through the registry every surface shares, and their reply goes back
as one chat message.

The reply is plain text with markdown, as `main` sends it; on Telegram every `/command` mention is
spelled as Telegram can send it back (`/foo-bar` -> `/foo_bar`).
"""
from __future__ import annotations

import os
import re
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from hermes.rpc.types import SessionId

if TYPE_CHECKING:
    from hermes.core.i18n import Strings
    from hermes.gateway.process.runtime import Runtime
    from hermes.slash import Reply

_MENTION = re.compile(r"(?<![\w:/])/([A-Za-z0-9][A-Za-z0-9_-]*)")
_INVALID = re.compile(r"[^a-z0-9_]")
_UNDERSCORES = re.compile(r"_{2,}")
_PAGE = {"telegram": 15}


class GatewayHost:
    def __init__(self, runtime: Runtime, platform: str, session: str, *, running: bool) -> None:
        from hermes.core.i18n import Strings
        from hermes.slash import Surface

        self.surface = Surface.GATEWAY
        self.home = runtime.home
        self.config: Mapping[str, Any] = runtime.tree
        self.environ: Mapping[str, str] = _environ(runtime)
        self.strings: Strings = Strings.for_profile(runtime.home.path, runtime.tree, self.environ)
        self.cwd = runtime.home.path
        self._runtime = runtime
        self._session = session
        self._running = running
        self._settings: dict[str, Any] = {"page_size": _PAGE.get(platform, 20),
                                          "busy_input_mode": runtime.settings.busy_mode}

    @property
    def busy(self) -> bool:
        return self._running

    @property
    def session_id(self) -> str | None:
        return self._session

    def messages(self) -> Sequence[Mapping[str, Any]]:
        rows, _more = self._runtime.app.services.catalog.messages(SessionId(self._session), before=None,
                                                                  limit=10_000)
        return [{"role": row.role, "content": row.content, "timestamp": row.timestamp} for row in rows]

    def setting(self, name: str) -> Any:
        return self._settings.get(name)

    def set_setting(self, name: str, value: Any) -> None:
        self._settings[name] = value


def run(runtime: Runtime, platform: str, session: str, text: str, *, running: bool) -> str:
    """The chat message that answers *text* (`/name args`), or "" when the command says nothing."""
    from hermes.slash import dispatch

    # The agent stack loaded and the bundled skills synced first, as before any server verb that reads
    # them (`hermes.rpc.assembly.Modules`): `/help` lists the skill commands.
    runtime.app.services.engine.modules.load()
    reply = dispatch(text, GatewayHost(runtime, platform, session, running=running))
    return mentions(_text(reply), platform)


def _text(reply: Reply) -> str:
    return reply.plain().strip("\n")


def mentions(text: str, platform: str) -> str:
    """On Telegram, each `/command` mention as a name Telegram allows (`[a-z0-9_]`); a name that would
    lose letters stays as written."""
    if platform != "telegram":
        return text

    def telegram(match: re.Match[str]) -> str:
        lowered = match.group(1).lower().replace("-", "_")
        if any(ch.isalnum() for ch in _INVALID.findall(lowered)):
            return match.group(0)
        name = _UNDERSCORES.sub("_", _INVALID.sub("", lowered)).strip("_")
        return f"/{name}" if name else match.group(0)

    return _MENTION.sub(telegram, text)


def _environ(runtime: Runtime) -> dict[str, str]:
    """The process environment with the profile's `.env` over it, as a turn sees it."""
    from hermes.core.config.store import ConfigStore

    base = dict(os.environ)
    try:
        return {**base, **ConfigStore(runtime.home.path).env().resolve(base)}
    except (OSError, ValueError):
        return base
