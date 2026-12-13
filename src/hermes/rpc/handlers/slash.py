"""Slash commands over the wire, from the one registry every surface shares (`hermes.slash`).

`commands.list` serves the commands the terminal runs, as `main`'s terminal UI offers them: registry
order, aliases after their command, minus the names its palette leaves out
(`Registry.terminal_ui_hidden`), each marked `shared` (offered on messaging too) or not.
`commands.run` runs a line through `hermes.slash.dispatch` on a host made of this server's session
and answers the reply as text. A reply's effect is applied here when the server can: a switch of
session goes back in `CommandResult.session`, an interrupt stops the running turn, a prompt to send
is sent as a turn under the command's own request id (so a retried command sends it once).
"""

import hashlib
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.core.json import JsonMapping, JsonObject, JsonValue
from hermes.rpc import methods as m
from hermes.rpc.handlers import turns
from hermes.rpc.types import Command, SessionId
from hermes.slash import Effect, Surface, bind, dispatch, groups, registry

if TYPE_CHECKING:
    from hermes.core.i18n import Strings
    from hermes.rpc.assembly import Services
    from hermes.rpc.server import Call
    from hermes.slash import Reply
    from hermes.tools.toolsets import Selection

# Commands a client draws itself: the composer, the screen, the window.
CLIENT = frozenset({"quit", "new", "clear", "redraw", "skin"})
# Commands `capabilities.commands_run` answers before the table, because they change what this server
# publishes: /title and /branch (sessions.changed), /model.
OWN = frozenset({"title", "branch", "model"})


def listed(strings: Strings) -> tuple[Command, ...]:
    table = registry()
    hidden = table.terminal_ui_hidden
    return tuple(
        Command(name=command.name, description=strings.get(f"slash.{command.name}.description") or command.description,
                aliases=tuple(alias for alias in command.aliases if alias not in hidden), args=command.args,
                category=command.category, runs="client" if command.name in CLIENT else "server",
                shared=table.shared(command))
        for command in table.commands if command.runs_on(Surface.CLI) and command.name not in hidden)


class RpcHost:
    """One `commands.run` call as a slash-command host (`hermes.slash.Host`). Display settings a
    command changes (`/verbose`, `/reasoning show`) are the client's to apply; saved choices go to
    config.yaml through the handlers themselves."""

    def __init__(self, services: Services, session: SessionId | None, environ: Mapping[str, str],
                 config: JsonMapping, strings: Strings) -> None:
        self.surface = Surface.CLI
        self.home = services.home
        self.profile_owner = services.profile_owner
        self.environ = environ
        self.config = config
        self.strings = strings
        self.cwd = Path.cwd()
        self._services = services
        self._session = session
        self._settings: JsonObject = {}

    @property
    def busy(self) -> bool:
        return self._session is not None and self._services.live.running(self._session) is not None

    @property
    def session_id(self) -> str | None:
        return self._session

    def messages(self) -> Sequence[Mapping[str, object]]:
        if self._session is None:
            return ()
        rows, _more = self._services.catalog.messages(self._session, before=None, limit=10_000)
        return [{"role": row.role, "content": row.content, "timestamp": row.timestamp,
                 **({"tool_calls": row.tool_calls} if row.tool_calls else {})} for row in rows]

    def platform_homes(self) -> dict[str, str | None]:
        from hermes.rpc.server import Fail

        messaging = self._services.messaging
        if messaging is None:
            raise Fail("unsupported", "Connect to a running gateway to inspect messaging.")
        return messaging.platform_homes()

    def selected_toolsets(self) -> Selection:
        if self._session and (active := self._services.engine.selected_toolsets(self._session)):
            return active
        from hermes.slash.reports import preview_selection

        platform = self.setting("platform")
        return preview_selection(self, platform if isinstance(platform, str) else "cli")

    def setting(self, name: str) -> JsonValue:
        return self._settings.get(name)

    def set_setting(self, name: str, value: JsonValue) -> None:
        self._settings[name] = value


TABLE = bind(RpcHost).table(Surface.CLI, groups.BASE, groups.TERMINAL, groups.REVIEW, groups.TOOLSETS, groups.PLATFORMS,
                             elsewhere=CLIENT | OWN)


def run(call: Call[Services], params: m.RunCommand, environ: Mapping[str, str], config: JsonMapping,
        strings: Strings, *, cwd: Path | None = None) -> m.CommandResult:
    host = RpcHost(call.services, params.session, environ, config, strings)
    host.cwd = cwd or call.services.home.path
    if call.connection.client == "tui" or (call.connection.authenticated_socket and
                                           call.connection.client in ("desktop", "web")):
        host.set_setting("platform", call.connection.client)
    reply = dispatch(params.line, host, TABLE)
    return _applied(call, params, reply)


def _applied(call: Call[Services], params: m.RunCommand, reply: Reply) -> m.CommandResult:
    output = reply.plain()
    if reply.confirm is not None:
        output = "\n".join(filter(None, (output, reply.confirm.title, reply.confirm.detail)))
    match reply.effect:
        case Effect.SKILL:
            key = params.session or SessionId("skill_" + hashlib.sha256(params.request.encode()).hexdigest()[:20])
            create = None if params.session else m.NewSession()
            turns.send(call, m.Send(session=key, request=params.request, text=reply.payload, skill=True, create=create))
            return m.CommandResult(output=f"Invoked {reply.payload.split()[0]}.", session=key if create else None)
        case Effect.RESUME:
            return m.CommandResult(output=output, session=SessionId(reply.payload))
        case Effect.INTERRUPT if params.session is not None:
            call.services.live.interrupt(params.session, None)
        case Effect.SUBMIT if params.session is None and reply.payload:
            key = SessionId("setup_" + hashlib.sha256(params.request.encode()).hexdigest()[:20])
            turns.send(call, m.Send(session=key, request=params.request, text=reply.payload, create=m.NewSession()))
            return m.CommandResult(output=output, session=key)
        case Effect.SUBMIT | Effect.QUEUE | Effect.STEER if params.session is not None and reply.payload:
            mode = "steer" if reply.effect is Effect.STEER else "queue"
            turns.send(call, m.Send(session=params.session, request=params.request, text=reply.payload, mode=mode))
        case _:
            pass
    return m.CommandResult(output=output)
