"""`hermes chat -q TEXT` without a terminal (or with `--oneshot`), and `-Q`: one turn, then exit.

`-q` prints the query line, a line per tool call, the answer in its box and the exit summary;
`-Q` prints only the answer on stdout and `session_id: ID` on stderr. Exit 0 when the model
answered, 130 when interrupted, 1 otherwise.
"""

import sys
import time
from typing import TYPE_CHECKING

from hermes.agent import EndReason, MemoryUnavailable, ToolStarted, TurnEnded
from hermes.cli.repl.host import Host
from hermes.cli.repl.launch import Launch, Mode
from hermes.core import units
from hermes.core.estop import Estop, paused_reply
from hermes.model import RouteError

if TYPE_CHECKING:
    from hermes.agent import TurnResult
    from hermes.cli.repl.conversation import Conversation
    from hermes.cli.repl.stream_json import Stream


def run(conversation: Conversation, launch: Launch, stream: Stream | None = None) -> int:
    quiet = launch.mode is Mode.QUIET
    view, strings = conversation.view, conversation.strings
    if not quiet:
        view.write(view.query_line(launch.query or ""))
    if conversation.missing is not None:
        if stream:
            stream.error = strings("cli.resume.session_not_found", session_id=conversation.missing)
        return _missing(conversation, quiet)
    from hermes.cli.gateway_demand import ensure_behind
    from hermes.cli.repl.launch import new_session_id

    ensure_behind(conversation.home, conversation.environ)   # main's `chat -q` ensures its gateway first
    try:
        host = Host(conversation.open(new_session_id()))
    except RouteError as error:
        if stream:
            stream.error = error.guidance()
        else:
            print(f"hermes: {error.guidance()}", file=sys.stderr)
        return 1
    if stream:
        stream.session = host.session.id
        # `main` names the session on stderr as its gateway opens it, new or continued (hermes_cli/gateway_chat.py)
        print(f"Session: {host.session.id}", file=sys.stderr, flush=True)
    if (held := paused_reply(Estop.of(conversation.home))) is not None:
        return _held(host, conversation, quiet, stream, held)
    if conversation.resumed and not stream and (line := conversation.resumed_line()):
        if quiet:
            print(line.plain, file=sys.stderr)
        else:
            view.write(line.styled)
    conversation.ready(units.epoch_seconds(time.time()))   # the query is dispatched
    try:
        host.submit(launch.query or "", images=launch.images)
        try:
            result = _drain(host, conversation, quiet, stream)
        except KeyboardInterrupt:
            host.interrupt()
            result = _drain(host, conversation, quiet, stream)
        host.session.end("cli_close")
    finally:
        host.session.close()
        conversation.close()
    if stream:
        stream.session = host.session.id
    elif quiet:
        if result.reason in (EndReason.ANSWER, EndReason.BUDGET, EndReason.ERROR) and result.text:
            print(result.text)
        elif result.error:
            print(strings("gateway.model.error_prefix", error=result.error), file=sys.stderr)
        print(f"\nsession_id: {host.session.id}", file=sys.stderr)
    else:
        if result.reason in (EndReason.ANSWER, EndReason.ERROR) or (result.reason is EndReason.BUDGET and result.text):
            view.write(view.answer(result.text))
        elif result.error:
            view.write(view.error_line(result.error))
        view.write(view.exit_summary(host.session.id, host.stats(), conversation.elapsed(), conversation.profile_flag))
    if result.reason in (EndReason.ANSWER, EndReason.ERROR):   # `main`: an internal error is not a failed turn
        return 0
    return 130 if result.reason is EndReason.INTERRUPTED else 1


def _held(host: Host, conversation: Conversation, quiet: bool, stream: Stream | None, notice: str) -> int:
    """`hermes pause` holds new turns on every surface: the query is not sent, and the notice is said where a
    failed turn's error goes (`main`'s gateway refuses the turn with it); exit 1."""
    view, strings = conversation.view, conversation.strings
    host.session.close()
    conversation.close()
    if stream:
        stream.text = stream.error = notice   # `main`'s result record carries it as both
    elif quiet:
        print(strings("gateway.model.error_prefix", error=notice), file=sys.stderr)
        print(f"\nsession_id: {host.session.id}", file=sys.stderr)
    else:
        view.write(view.error_line(notice))
        view.write(view.exit_summary(host.session.id, host.stats(), conversation.elapsed(), conversation.profile_flag))
    return 1


def _drain(host: Host, conversation: Conversation, quiet: bool, stream: Stream | None) -> TurnResult:
    view = conversation.view
    while True:
        event = host.wait(0.1)
        if event is None:
            continue
        host.settle(event)
        if isinstance(event, MemoryUnavailable) and not quiet:   # main's chat -q prints it before the reply
            print(event.notice, flush=True)                       # (-Q keeps stdout to the reply alone)
        if stream:
            stream.event(event)
        elif isinstance(event, ToolStarted) and not quiet and (line := view.tool_progress(event.call)):
            view.write(line)
        if isinstance(event, TurnEnded):
            return event.result


def _missing(conversation: Conversation, quiet: bool) -> int:
    view, strings = conversation.view, conversation.strings
    found_not = strings("cli.resume.session_not_found", session_id=conversation.missing)
    hint = strings("cli.resume.session_id_hint")
    if quiet:
        print(found_not, file=sys.stderr)
        print(hint, file=sys.stderr)
        return 1
    view.write(view.error_lines(found_not, hint))
    view.write(view.goodbye())
    return 1
