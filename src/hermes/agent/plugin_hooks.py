"""The plugin hooks a conversation fires around its own work (`hermes_plugin.hooks`): `model.request` and
`model.response` around each model call, `subagent.start` and `subagent.end` around each child,
`approval.request` and `approval.response` around each command a person is asked to allow, `question.open` and
`question.close` around every wait on a person (an approval, a clarify, a secret). Each is a
notify event: the plugin host delivers it off the turn's thread and its answer is ignored. Built only
when an enabled plugin declares one of these events, so a profile without such hooks pays nothing."""

import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from hermes.core.ids import SessionId
from hermes.model import AssistantTurn, Caller, ChatRequest, ModelError
from hermes.tools.questions.types import Approval, Clarify, Outcome, Question, Secret

if TYPE_CHECKING:
    from hermes.plugins import Plugins

_EVENTS = ("model.request", "model.response", "subagent.start", "subagent.end", "approval.request",
           "approval.response", "question.open", "question.close")


@dataclass(frozen=True, slots=True)
class Fired:
    """One profile's notify hooks, bound to a conversation."""

    fire: Callable[[str, Any], Any]
    wants: frozenset[str]
    session_id: SessionId

    @classmethod
    def of(cls, plugins: Plugins | None, session_id: SessionId) -> Fired | None:
        if plugins is None or not plugins.any_hooks:
            return None
        hooks = plugins.hooks()
        wanted = frozenset(name for name in _EVENTS if hooks.wants(name))
        return cls(hooks.fire, wanted, session_id) if wanted else None

    def model_call(self, caller: Caller, request: ChatRequest, purpose: str,
                   call: Callable[[], AssistantTurn]) -> AssistantTurn:
        """Run *call* (one model call through *caller*) between its request and response events. The
        response names the route that answered (a fallback, when the call fell back)."""
        from hermes_plugin.hooks import ModelRequest, ModelResponse

        request_id, route = uuid.uuid4().hex, caller.route
        if "model.request" in self.wants:
            self.fire("model.request", ModelRequest(self.session_id, request_id, route.provider, route.model,
                                                    purpose, request.messages, request.tools))
        started = time.monotonic()

        def respond(**fields: Any) -> None:
            if "model.response" in self.wants:
                answered = caller.route
                self.fire("model.response", ModelResponse(
                    self.session_id, request_id, answered.provider, answered.model, purpose,
                    duration_ms=int((time.monotonic() - started) * 1000), **fields))

        try:
            reply = call()
        except ModelError as error:
            respond(error=str(error))
            raise
        respond(text=reply.text, tool_calls=tuple({"id": c.id, "name": c.name, "arguments": c.arguments}
                                                  for c in reply.tool_calls), usage=_usage(reply))
        return reply

    def subagent_started(self, child_id: str, goal: str) -> None:
        if "subagent.start" in self.wants:
            from hermes_plugin.hooks import SubagentStart

            self.fire("subagent.start", SubagentStart(self.session_id, child_id, goal))

    def subagent_ended(self, child_id: str, outcome: str, summary: str) -> None:
        if "subagent.end" in self.wants:
            from hermes_plugin.hooks import SubagentEnd

            self.fire("subagent.end", SubagentEnd(self.session_id, child_id, outcome, summary))

    def approval_asked(self, request_id: str, command: str, description: str) -> None:
        if "approval.request" in self.wants:
            from hermes_plugin.hooks import ApprovalRequest

            self.fire("approval.request", ApprovalRequest(self.session_id, request_id, command, description))

    def approval_answered(self, request_id: str, choice: str) -> None:
        if "approval.response" in self.wants:
            from hermes_plugin.hooks import ApprovalResponse

            self.fire("approval.response", ApprovalResponse(self.session_id, request_id, choice, "person"))


    def question_opened(self, question_id: str, question: Question) -> None:
        if "question.open" in self.wants:
            from hermes_plugin.hooks import Asked, QuestionOpen

            match question:
                case Approval(title=title, detail=detail):
                    opened = QuestionOpen(self.session_id, question_id, "approval", detail or title)
                case Clarify(questions=questions):
                    asked = tuple(Asked(q.id, q.question, q.choices, q.multi_select) for q in questions)
                    opened = QuestionOpen(self.session_id, question_id, "clarify",
                                          asked[0].question if asked else "", asked)
                case Secret(name=name, description=description):
                    opened = QuestionOpen(self.session_id, question_id, "secret", description, name=name)
            self.fire("question.open", opened)

    def question_closed(self, question_id: str, question: Question, outcome: Outcome) -> None:
        if "question.close" in self.wants:
            from hermes_plugin.hooks import QuestionClose

            kind = "approval" if isinstance(question, Approval) else "clarify" if isinstance(question, Clarify) \
                else "secret"
            self.fire("question.close", QuestionClose(self.session_id, question_id, kind, outcome.value))


def _usage(reply: AssistantTurn) -> Any:
    from hermes_plugin.hooks import Usage

    usage = reply.usage
    if usage is None:
        return Usage()
    return Usage(input=usage.input_tokens, output=usage.completion_tokens, cache_read=usage.cache_read_tokens,
                 cache_write=usage.cache_write_tokens, reasoning=usage.reasoning_tokens)
