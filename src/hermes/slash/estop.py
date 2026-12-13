"""`/pause [reason]` and `/pause off`: the emergency stop (`hermes.core.estop`) from any surface, with the reply
`main` gives on every one (`agent.estop.pause_command`). New cron, kanban and gateway work waits while it is on;
work already running finishes, and slash commands still pass."""

from hermes.core.estop import Estop
from hermes.slash.reply import Call, Host, Reply

_OFF = frozenset({"off", "resume", "stop", "disengage"})


def _answer(call: Call[Host]) -> str:
    t, words = call.host.strings, call.args.strip()
    estop = Estop.of(call.host.home)
    if words.lower() in _OFF:
        return t("gateway.pause.resumed") if estop.lift() else t("gateway.pause.not_paused")
    state = estop.state()
    if state is not None and not words:
        suffix = t("gateway.pause.reason_suffix", reason=state.reason) if state.reason else ""
        return t("gateway.pause.already_paused", suffix=suffix)
    estop.engage(words or None)
    return t("gateway.pause.paused", suffix=t("gateway.pause.reason_suffix", reason=words) if words else "")


def pause(call: Call[Host]) -> Reply:
    """The terminal's form: `main`'s CLI prints the reply two spaces in."""
    return Reply.indented(_answer(call))


def pause_chat(call: Call[Host]) -> Reply:
    return Reply.say(_answer(call))
