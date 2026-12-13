"""A chat as a slash-command host (`hermes.slash.Host`): the commands the gateway does not answer
itself (`inbound.chat_commands`) run here, through the registry every surface shares, and their reply goes back
as one chat message.

The reply is plain text with markdown, as `main` sends it; on Telegram every `/command` mention is
spelled as Telegram can send it back (`/foo-bar` -> `/foo_bar`).
"""

import os
import re
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from hermes.rpc.types import SessionId
from hermes.slash import Surface, bind, groups

if TYPE_CHECKING:
    from hermes.core.i18n import Strings
    from hermes.gateway.process.runtime import Runtime
    from hermes.gateway.types import Inbound
    from hermes.slash.skills import ChatSkill

_MENTION = re.compile(r"(?<![\w:/])/([A-Za-z0-9][A-Za-z0-9_-]*)")
_INVALID = re.compile(r"[^a-z0-9_]")
_UNDERSCORES = re.compile(r"_{2,}")
_PAGE = {"telegram": 15}


class GatewayHost:
    def __init__(self, runtime: Runtime, platform: str, session: SessionId, *, running: bool) -> None:
        from hermes.core.i18n import Strings

        self.surface = Surface.GATEWAY
        self.home = runtime.home
        self.profile_owner = runtime.app.services.profile_owner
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
        rows, _more = self._runtime.app.services.catalog.messages(self._session, before=None,
                                                                  limit=10_000)
        return [{"role": row.role, "content": row.content, "timestamp": row.timestamp} for row in rows]

    def setting(self, name: str) -> Any:
        return self._settings.get(name)

    def set_setting(self, name: str, value: Any) -> None:
        self._settings[name] = value


# What `inbound.chat_commands` answers itself, before this table: the chat's own lifecycle and settings.
CHAT = frozenset({"start", "stop", "new", "queue", "steer", "approve", "deny", "busy", "sethome", "status", "platforms",
                  "restart"})

TABLE = bind(GatewayHost).table(Surface.GATEWAY, groups.BASE, groups.REVIEW, elsewhere=CHAT)


def skill_check(runtime: Runtime, platform: str, session: SessionId, name: str, args: str) -> ChatSkill | None:
    """Messaging accepts exact filesystem skill and bundle names, never an interactive plugin command."""
    from hermes.slash.skills import chat_command

    runtime.app.services.engine.modules.load()
    host = GatewayHost(runtime, platform, session, running=False)
    host.environ = {**host.environ, "HERMES_SESSION_PLATFORM": platform}
    return chat_command(host, platform, "/" + name, args)


def run(runtime: Runtime, inbound: Inbound, session: SessionId, text: str, *, running: bool) -> tuple[str, str | None]:
    """The reply to the command and any setup question to send through this same conversation."""
    from hermes.slash import Effect, dispatch

    runtime.app.services.engine.modules.load()
    chat = inbound.chat
    host = GatewayHost(runtime, chat.platform, session, running=running)
    host.environ = {
        **host.environ, "HERMES_SESSION_PLATFORM": chat.platform, "HERMES_SESSION_CHAT_ID": chat.chat_id,
        "HERMES_SESSION_THREAD_ID": chat.thread_id or "", "HERMES_SESSION_CHAT_NAME": chat.name or "",
        "HERMES_SESSION_MESSAGE_ID": inbound.message_id or "",
        "HERMES_SESSION_USER_ID": (inbound.sender.id if inbound.sender else None) or "",
        "HERMES_SESSION_SCOPE_ID": chat.scope_id or "",
    }
    reply = dispatch(text, host, TABLE)
    return mentions(reply.plain().strip("\n"), chat.platform), reply.payload if reply.effect is Effect.SUBMIT else None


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
