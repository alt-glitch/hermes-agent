"""A pre-inference veto closes the turn locally. A vetoed prompt is display-only metadata."""

import uuid
from typing import TYPE_CHECKING

from hermes.agent.conversation.codec import WITHHELD
from hermes.agent.conversation.parts import UserMessage
from hermes.agent.events import EndReason, MessageStarted, TurnResult
from hermes.core import ids
from hermes.model import AssistantTurn, Finish, TextDelta
from hermes.model.cancel import Stop
from hermes.tools.shell_hooks import Block, Context

if TYPE_CHECKING:
    from hermes.agent.turn import Turn

VETO = "blocked_by_plugin_pre_llm_call"


def prepare(turn: Turn, text: str, uid: str | None) -> str | TurnResult:
    """Run before loading any attachments, recalling memory or making a model call."""
    hooks = turn.tools.shell_hooks
    if hooks is None:
        return ""
    fields: dict[str, object] = {"session_id": turn.session_id or "", "platform": turn.tools.platform,
                                 "model": turn.caller.route.model}
    if turn.tools.turn == 1:
        hooks.fire("on_session_start", fields, turn.cancel)
    if "pre_llm_call" not in hooks.commands:
        return ""
    fields.update(user_message=text, conversation_history=turn.transcript.messages,
                  is_first_turn=not turn.transcript.users)
    responses = hooks.fire("pre_llm_call", fields, turn.cancel)
    if turn.cancel.is_set:
        stop = turn.cancel.stop or Stop()
        return TurnResult(EndReason.INTERRUPTED, error=stop.reason, exit_reason=stop.exit_reason())
    for response in responses:
        if isinstance(response, Block):
            turn.transcript.append_user(UserMessage.typed(WITHHELD), uid=uid, withheld=text)
            reply = ids.message_uid(uuid.uuid4().hex)
            turn.emit(MessageStarted(reply))
            if turn.displayed:
                turn.emit(TextDelta(response.message))
            turn.transcript.append_assistant(AssistantTurn(response.message, (), Finish.STOP), uid=reply)
            return TurnResult(EndReason.ANSWER, response.message, exit_reason=VETO, withheld=True)
    return "\n\n".join(reply.text for reply in responses if isinstance(reply, Context))


def finish(turn: Turn, result: TurnResult) -> None:
    if hooks := turn.tools.shell_hooks:
        fields: dict[str, object] = {"session_id": turn.session_id or "", "platform": turn.tools.platform,
                                     "model": turn.caller.route.model, "turn_exit_reason": result.exit_reason,
                                     "completed": result.reason in (EndReason.ANSWER, EndReason.ERROR),
                                     "failed": result.reason == EndReason.MODEL_ERROR,
                                     "interrupted": result.reason == EndReason.INTERRUPTED}
        if result.api_calls:
            hooks.fire("post_llm_call", fields, turn.cancel)
        hooks.fire("on_session_end", fields, turn.cancel)
