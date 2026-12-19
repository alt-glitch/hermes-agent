"""A chat as a slash-command host (`hermes.slash.Host`): the commands the gateway does not answer
itself (`inbound.chat_commands`) run here, through the registry every surface shares, and their reply goes back
as one chat message.

The reply is plain text with markdown, as `main` sends it; on Telegram every `/command` mention is
spelled as Telegram can send it back (`/foo-bar` -> `/foo_bar`).
"""

import json
import os
import re
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.core.config.views import KanbanSection, ModelSection
from hermes.core.paths import user_home
from hermes.gateway.delivery import footer as footers
from hermes.gateway.inbound.routing import live_session
from hermes.gateway.keys import single_principal
from hermes.gateway.process.updates import marker
from hermes.rpc.handlers.slash import ServerHost
from hermes.rpc.types import SessionId
from hermes.slash import Effect, Surface, bind, dispatch, groups, plugin_command, split

if TYPE_CHECKING:
    from hermes.gateway.delivery.feed import Later
    from hermes.gateway.process.runtime import Runtime
    from hermes.gateway.types import Inbound
    from hermes.slash.reply import Confirm, Pick, Reply
    from hermes.slash.session import Produced
    from hermes.slash.skills import ChatSkill

_MENTION = re.compile(r"(?<![\w:/])/([A-Za-z0-9][A-Za-z0-9_-]*)")
_INVALID = re.compile(r"[^a-z0-9_]")
_UNDERSCORES = re.compile(r"_{2,}")
_PAGE = {"telegram": 15}
LOGIN_BLOCKED = frozenset({"ntfy", "raft", "a2a"})   # `main`'s `_LOGIN_BLOCKED_PLATFORMS`


class GatewayHost(ServerHost):
    """A chat's conversation as a slash-command host: the server's session capabilities
    (`rpc.handlers.slash.ServerHost`) over the route's live session, with the chat's page size and busy
    rule. A chat is busy while its turn runs and until `/stop` has been answered (`chat_commands`)."""

    def __init__(self, runtime: Runtime, platform: str, session: SessionId, *, running: bool,
                 admin: bool = False, inbound: Inbound | None = None) -> None:
        from hermes.core.i18n import Strings

        environ = _environ(runtime)
        super().__init__(runtime.app.services, live_session(session), environ, runtime.tree,
                         Strings.for_profile(runtime.home.path, runtime.tree, environ), Surface.GATEWAY,
                         Path(runtime.cwd) if runtime.cwd else runtime.home.path)   # where its turns run (engine rule)
        self._running = running
        self._runtime = runtime
        self.admin = admin   # the sender may change profile-wide settings (`slash_access`, main's re-check)
        self.inbound = inbound
        # what the command sends the chat that sent it, later and from any thread (`feed.Later`): a line, an answer
        # the agent produced (its files after its text), a file as a document
        self.deliver: Callable[[str], None] | None = None
        self.side_source = platform
        self.deliver_result: Callable[[str, str, str], None] | None = None
        self.send_file: Callable[[Path, str], None] | None = None
        self.outbox: Later | None = None   # what `deliver`, `deliver_result` and `send_file` go through
        self.set_setting("page_size", _PAGE.get(platform, 20))
        self.set_setting("busy_input_mode", runtime.settings.busy_mode)

    @property
    def busy(self) -> bool:
        return self._running

    def later(self, text: str) -> None:
        """A line for the chat that sent the command, as its own message (`deliver`); a host with no chat to send to
        (a skill check) shows it on the conversation's stream."""
        if self.deliver is not None:
            self.deliver(text)
        else:
            super().later(text)

    def direct_message(self) -> bool:
        """`main`'s paired-DM rule for /login: a private chat with an id, not on ntfy, raft or a2a."""
        if self.inbound is None:
            return False
        chat = self.inbound.chat
        return chat.chat_type.value == "dm" and bool(chat.chat_id) and chat.platform not in LOGIN_BLOCKED

    def later_produced(self, answer: Produced) -> None:
        """`main`'s background delivery (run_background.py): the text without its `MEDIA:` lines, then each file as
        its kind; header + *empty* when there is neither (`feed.Later.result`)."""
        if self.deliver_result is not None:
            self.deliver_result(answer.header, answer.text, answer.empty)
        else:
            super().later_produced(answer)

    def platform_key(self) -> str:
        """This chat's platform as `display.platforms` names it (`main`'s `_platform_config_key`)."""
        return self.inbound.chat.platform if self.inbound is not None else self.side_source

    def tool_progress(self) -> str:
        """The tool progress this chat's platform shows now, config.yaml as it is (`Runtime.display`)."""
        return self._runtime.display(self.inbound.chat).tool_progress if self.inbound is not None else "all"

    def footer(self) -> tuple[bool, tuple[str, ...]]:
        """The runtime footer in force for this chat's platform, config.yaml as it is (`Runtime.footer`)."""
        if self.inbound is None:
            return False, ()
        found = self._runtime.footer(self.inbound.chat)
        return found.enabled, found.fields

    def footer_preview(self, fields: tuple[str, ...]) -> str:
        """`main`'s `/footer on` example: the model the next turn runs (the open conversation's, else config.yaml's),
        no context reading yet, and the folder turns run in (`footer.line`)."""
        opened = self._services.engine.peek(self._session) if self._session else None
        model = opened.route.model if opened is not None else str(ModelSection.of(self.config).default or "")
        home = user_home(self.environ)
        return footers.line(fields, model=model, context_tokens=0, context_window=0, cwd=self.cwd, seconds=None,
                            home=Path(home) if home else None)

    def send_document(self, path: Path, caption: str) -> bool:
        """`main`'s `/save` document: *path*, alone in a folder of its own, goes to this chat with *caption*, ahead of
        the command's reply, and the folder is removed once it is sent; False when this chat cannot be sent one."""
        if self.outbox is None:
            return False
        self.outbox.file(path, caption, scratch=True)
        return True

    def update_in_flight(self) -> bool:
        """An earlier chat `/update` of this profile has not finished (`main`'s `already_running` check)."""
        updates = self._runtime.updates
        return updates is not None and updates.in_flight()

    def updates_allowed(self) -> bool:
        """A chat on this platform may ask for `/update` (`main`'s `_UPDATE_ALLOWED_PLATFORMS` and its plugin
        platforms' `allow_update_command`)."""
        platform = self._runtime.platforms.get(self.inbound.chat.platform) if self.inbound is not None else None
        return platform is not None and platform.updates

    @property
    def home_path(self) -> Path:
        """The profile home a chat `/update` writes its output and exit status into (`start_update`)."""
        return self._runtime.home.path

    def start_update(self, launch: Callable[[], subprocess.Popen[bytes]]) -> None:
        """Record this chat as the one an update answers, *launch* it (`hermes.services.update.chat.start` for
        `home_path`) and follow it in this chat: its output, how it ended, the summary after the restart it causes
        (`process.updates`). An OSError when it cannot start (`gateway.update.start_failed`); nothing is left
        behind then."""
        updates, inbound = self._runtime.updates, self.inbound
        if updates is None or inbound is None:
            raise OSError("this gateway cannot follow an update")
        key = self._runtime.router.resolve(inbound.chat, inbound.sender)
        updates.start(launch, marker(inbound.chat, inbound.sender.id, key, inbound.message_id,
                                     self._runtime.home.profile.name))

    def chat_yolo(self) -> bool:
        """Whether this chat's `/yolo` bypass is on: stored on its route, or on in its open conversation (`main`'s
        `_handle_yolo_command` reads both: after a restart only the stored flag is set)."""
        if self.inbound is None:
            return False
        key = self._runtime.router.resolve(self.inbound.chat, self.inbound.sender)
        opened = self._session is not None and self._services.engine.peek(self._session)
        return self._runtime.router.yolo(key) is True or bool(opened and opened.tool_state.approvals.yolo)

    def set_chat_yolo(self, on: bool) -> None:
        """Turn this chat's `/yolo` bypass *on* or off: stored on its route first (a restart keeps it, and a turn
        restoring meanwhile never revives what is being turned off), then on its open conversation (`main`'s
        `toggle_session_yolo`). The route is made when the chat has none yet (a first-message `/yolo`)."""
        if self.inbound is None:
            return
        route = self._runtime.router.route(self.inbound.chat, self.inbound.sender, self.inbound.message_id)
        self._runtime.router.set_yolo(route.key, on)
        if (opened := self._services.engine.peek(route.live_session)) is not None:
            opened.tool_state.approvals.yolo = on

    def single_principal(self) -> bool:
        """Whether this chat's conversation is its sender's alone, so a session-wide bypass reaches nobody else
        (`keys.single_principal`; `main` refuses `/yolo` on in a shared chat)."""
        return self.inbound is not None and single_principal(self.inbound.chat, self.inbound.sender,
                                                             self._runtime.router.policy)

    def subscribe(self, task: str, board: str | None) -> bool:
        """`main`'s gateway `_kanban_auto_subscribe`: this chat follows a card created from it (notify and wake),
        unless `kanban.auto_subscribe_on_create` is off; a subscription it already has keeps its delivery mode."""
        if self.inbound is None or not KanbanSection.of(self.config).auto_subscribe_on_create:
            return False
        chat, sender = self.inbound.chat, self.inbound.sender
        on_board = ("--board", board) if board else ()
        status, listed = self.hermes("kanban", *on_board, "notify-list", task, "--json")
        try:
            rows = json.loads(listed) if status == 0 else []
        except ValueError:
            rows = []
        if any(row.get("platform") == chat.platform and row.get("chat_id") == chat.chat_id
               and (row.get("thread_id") or "") == (chat.thread_id or "") for row in rows):
            return True
        kind = chat.chat_type.value if chat.chat_type.value in {"dm", "group", "channel", "thread"} else "group"
        options = [("--thread-id", chat.thread_id), ("--user-id", sender.id if sender else None),
                   ("--parent-chat-id", chat.parent_id)]
        return self.hermes("kanban", *on_board, "notify-subscribe", task, "--platform", chat.platform,
                           "--chat-id", chat.chat_id, "--chat-type", kind, "--delivery-mode", "notify+wake",
                           *(word for flag, value in options if value for word in (flag, value)))[0] == 0


# What `inbound.chat_commands` answers itself, before this table: the chat's own lifecycle and settings.
CHAT = frozenset({"start", "stop", "new", "queue", "steer", "approve", "deny", "busy", "sethome", "status", "platforms",
                  "restart", "whoami"})

TABLE = bind(GatewayHost).table(Surface.GATEWAY, groups.BASE, groups.STOP, groups.REVIEW, groups.CHAT_REWIND,
                                groups.CHAT_WORKFLOWS, groups.CHAT_SETTINGS, groups.CHAT_COMPRESS,
                                groups.CHAT_PERSONALITY, groups.CHAT_INFO,
                                groups.CHAT_REPORTS, groups.CHAT_ROLLBACK, groups.CHAT_AGENTS, groups.CHAT_DIFF,
                                groups.CHAT_PAUSE, groups.CHAT_INIT,
                                groups.CHAT_SUBCOMMANDS, groups.CHAT_DEBUG, groups.CHAT_UPDATE, groups.CHAT_YOLO,
                                groups.CHAT_SAVE, groups.CHAT_DISPLAY,
                                groups.CHAT_BILLING, groups.CHAT_LOGIN,
                                groups.REFINE, groups.CHAT_ASIDE, groups.CHAT_BACKGROUND, groups.CHAT_RELOAD,
                                elsewhere=CHAT)


def skill_check(runtime: Runtime, platform: str, session: SessionId, name: str, args: str) -> ChatSkill | None:
    """Messaging accepts exact filesystem skill and bundle names, never an interactive plugin command."""
    from hermes.slash.skills import chat_command

    runtime.app.services.engine.modules.load()
    host = GatewayHost(runtime, platform, session, running=False)
    host.environ = {**host.environ, "HERMES_SESSION_PLATFORM": platform}
    return chat_command(host, platform, "/" + name, args)


type Ran = tuple[str, str | None, Confirm | None, Pick | None]


def run(runtime: Runtime, inbound: Inbound, session: SessionId, text: str,
        *, running: bool, admin: bool = False, deliver: Later | None = None,
        picked: Sequence[str] | None = None) -> Ran:
    """The reply to the command, a message to send as the chat's next turn (`/retry`, a setup
    question), the question to ask before a destructive command runs, and the choice it needs before it can answer.
    *deliver* sends the chat what the command finishes after its reply. *picked*: the chat asks a command's
    choices (`slash.Pick`) and these are the answers so far; None: a command that would ask answers as if
    cancelled."""
    host = _host(runtime, inbound, session, running=running, admin=admin, deliver=deliver)
    return _ran(dispatch(text, host, TABLE, picked=picked), inbound.chat.platform)


def run_plugin(runtime: Runtime, inbound: Inbound, session: SessionId, text: str,
               *, running: bool, admin: bool = False, deliver: Later | None = None,
               picked: Sequence[str] | None = None) -> Ran | None:
    """`run` for an enabled plugin's `/command` (`main` dispatches a plugin's registered commands in chats); None
    when no plugin owns the word."""
    host = _host(runtime, inbound, session, running=running, admin=admin, deliver=deliver)
    word, args = split(text)
    reply = plugin_command(word, args, host, picked)
    return None if reply is None else _ran(reply, inbound.chat.platform)


def _host(runtime: Runtime, inbound: Inbound, session: SessionId, *, running: bool, admin: bool,
          deliver: Later | None) -> GatewayHost:
    runtime.app.services.engine.modules.load()
    chat = inbound.chat
    host = GatewayHost(runtime, chat.platform, session, running=running, admin=admin, inbound=inbound)
    if deliver is not None:
        host.deliver, host.deliver_result, host.send_file = deliver.line, deliver.result, deliver.file
        host.outbox = deliver
    host.environ = {
        **host.environ, "HERMES_SESSION_PLATFORM": chat.platform, "HERMES_SESSION_CHAT_ID": chat.chat_id,
        "HERMES_SESSION_THREAD_ID": chat.thread_id or "", "HERMES_SESSION_CHAT_NAME": chat.name or "",
        "HERMES_SESSION_MESSAGE_ID": inbound.message_id or "",
        "HERMES_SESSION_USER_ID": (inbound.sender.id if inbound.sender else None) or "",
        "HERMES_SESSION_SCOPE_ID": chat.scope_id or "",
    }
    return host


def _ran(reply: Reply, platform: str) -> Ran:
    seed = reply.payload if reply.effect is Effect.SUBMIT else None
    pick = reply.pick if reply.effect is Effect.PICK else None
    return mentions(reply.plain().strip("\n"), platform), seed, reply.confirm, pick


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
