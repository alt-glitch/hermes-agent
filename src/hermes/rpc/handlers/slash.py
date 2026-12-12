"""Slash commands over the wire, from the one registry every surface shares (`hermes.slash`).

`commands.list` serves the commands the terminal runs, as `main`'s terminal UI offers them: registry
order, aliases after their command, minus the names its palette leaves out
(`Registry.terminal_ui_hidden`), each marked `shared` (offered on messaging too) or not.
`commands.run` runs a line through `hermes.slash.dispatch` on a host made of this server's session
and answers the reply as text. A reply's effect is applied here when the server can: a switch of
session goes back in `CommandResult.session`, an interrupt stops the running turn, a prompt to send
is sent as a turn under the command's own request id (so a retried command sends it once).
"""

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.rpc import methods as m
from hermes.rpc.types import Command, SessionId

if TYPE_CHECKING:
    from hermes.core.i18n import Strings
    from hermes.rpc.assembly import Services
    from hermes.rpc.server import Call
    from hermes.slash import Reply

# Commands a client draws itself: the composer, the screen, the window.
CLIENT = frozenset({"quit", "new", "clear", "redraw", "skin"})


def listed(strings: Strings) -> tuple[Command, ...]:
    from hermes.slash import Surface, registry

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
                 config: Mapping[str, Any], strings: Strings) -> None:
        from hermes.slash import Surface

        self.surface = Surface.CLI
        self.home = services.home
        self.environ = environ
        self.config = config
        self.strings = strings
        self.cwd = Path.cwd()
        self._services = services
        self._session = session
        self._settings: dict[str, Any] = {}

    @property
    def busy(self) -> bool:
        return self._session is not None and self._services.live.running(self._session) is not None

    @property
    def session_id(self) -> str | None:
        return self._session

    def messages(self) -> Sequence[Mapping[str, Any]]:
        if self._session is None:
            return ()
        rows, _more = self._services.catalog.messages(self._session, before=None, limit=10_000)
        return [{"role": row.role, "content": row.content, "timestamp": row.timestamp,
                 **({"tool_calls": row.tool_calls} if row.tool_calls else {})} for row in rows]

    def setting(self, name: str) -> Any:
        return self._settings.get(name)

    def set_setting(self, name: str, value: Any) -> None:
        self._settings[name] = value


def run(call: Call[Services], params: m.RunCommand, environ: Mapping[str, str], config: Mapping[str, Any],
        strings: Strings) -> m.CommandResult:
    from hermes.slash import dispatch

    host = RpcHost(call.services, params.session, environ, config, strings)
    if call.connection.authenticated_socket and call.connection.client in ("desktop", "web"):
        host.set_setting("platform", call.connection.client)
    reply = dispatch(params.line, host)
    return _applied(call, params, reply)


def _applied(call: Call[Services], params: m.RunCommand, reply: Reply) -> m.CommandResult:
    from hermes.slash import Effect

    output = reply.plain()
    if reply.confirm is not None:
        output = "\n".join(filter(None, (output, reply.confirm.title, reply.confirm.detail)))
    match reply.effect:
        case Effect.RESUME:
            return m.CommandResult(output=output, session=SessionId(reply.payload))
        case Effect.INTERRUPT if params.session is not None:
            call.services.live.interrupt(params.session, None)
        case Effect.SUBMIT if params.session is None and reply.payload:
            import hashlib

            from hermes.rpc.handlers import turns

            key = SessionId("setup_" + hashlib.sha256(params.request.encode()).hexdigest()[:20])
            turns.send(call, m.Send(session=key, request=params.request, text=reply.payload, create=m.NewSession()))
            return m.CommandResult(output=output, session=key)
        case Effect.SUBMIT | Effect.QUEUE | Effect.STEER if params.session is not None and reply.payload:
            from hermes.rpc.handlers import turns

            mode = "steer" if reply.effect is Effect.STEER else "queue"
            turns.send(call, m.Send(session=params.session, request=params.request, text=reply.payload, mode=mode))
        case _:
            pass
    return m.CommandResult(output=output)
