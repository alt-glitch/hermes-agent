"""The agent's questions as editor dialogs, and the editor's answers as `turn.respond` answers.

An approval is a `session/request_permission` card. A clarify is an `elicitation/create` form when
the editor said in `initialize` that it renders forms, else a permission card whose options are the
suggested answers plus Skip (the one dialog every editor renders). A card is shown as a pending
tool call; once settled it is closed `completed` (allowed) or `failed` (anything else), so it does
not stay pending in the transcript.

A clarify prompt holds one to five questions; each is put to the editor in turn and the answers
go back together.

A dismissed card or a lost editor is not an answer: the question stays open for another client.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from acp.schema import (
    AllowedOutcome,
    DeniedOutcome,
    PermissionOption,
    PermissionOptionKind,
    RequestPermissionResponse,
    ToolCallProgress,
    ToolCallUpdate,
)

from hermes.rpc.acp.tool_calls import text_content
from hermes.rpc.types import (
    Answer,
    ApprovalAnswer,
    ApprovalDecision,
    ApprovalPrompt,
    ClarifyAnswer,
    ClarifyPrompt,
    ClarifyQuestion,
)

type Json = Any

ELICITATION = "elicitation/create"
SKIP = "skip"

# Option id -> the decision it stands for; ids are stable whichever subset is offered.
DECISIONS: dict[str, ApprovalDecision] = {"allow_once": "once", "allow_session": "session",
                                          "allow_always": "always", "deny": "deny", "deny_always": "deny"}
_OPTIONS: tuple[tuple[str, PermissionOptionKind, str], ...] = (
    ("allow_once", "allow_once", "Allow once"), ("allow_session", "allow_always", "Allow for session"),
    ("allow_always", "allow_always", "Allow always"), ("deny", "reject_once", "Deny"),
    ("deny_always", "reject_always", "Deny always"))


@dataclass(frozen=True, slots=True)
class Card:
    """A `session/request_permission` dialog, shown as the pending tool call *tool_call*."""

    tool_call: ToolCallUpdate
    options: tuple[PermissionOption, ...]
    read: Callable[[RequestPermissionResponse], Answer | None]
    """The answer a reply gives, or None when it gives none (dismissed, unknown option)."""


@dataclass(frozen=True, slots=True)
class Form:
    """An `elicitation/create` form (not in the SDK's schema at its pinned version: raw JSON)."""

    params: dict[str, Json]
    read: Callable[[Json], Answer | None]


type Question = Card | Form


def _chosen(reply: RequestPermissionResponse) -> str | None:
    return reply.outcome.option_id if isinstance(reply.outcome, AllowedOutcome) else None


def _read_approval(options: tuple[PermissionOption, ...]) -> Callable[[RequestPermissionResponse], Answer | None]:
    offered = {o.option_id for o in options}

    def read(reply: RequestPermissionResponse) -> Answer | None:
        chosen = _chosen(reply)
        return ApprovalAnswer(decision=DECISIONS[chosen]) if chosen is not None and chosen in offered else None

    return read


def _answered(qid: str, value: str | tuple[str, ...]) -> ClarifyAnswer:
    return ClarifyAnswer(answers={qid: value})


def _read_card(qid: str, answers: dict[str, str]) -> Callable[[RequestPermissionResponse], Answer | None]:
    def read(reply: RequestPermissionResponse) -> Answer | None:
        # A dismissed card is the Skip a form decline sends; only an unknown option is no answer.
        if isinstance(reply.outcome, DeniedOutcome):
            return _answered(qid, "")
        text = answers.get(reply.outcome.option_id)
        return None if text is None else _answered(qid, text)

    return read


def _read_form(qid: str) -> Callable[[Json], Answer | None]:
    def read(reply: Json) -> Answer | None:
        if not isinstance(reply, dict) or reply.get("action") not in ("accept", "decline", "cancel"):
            return None
        if reply["action"] != "accept":
            return _answered(qid, "")
        value = (reply.get("content") or {}).get("answer")
        if isinstance(value, list) and all(isinstance(item, str) for item in value):
            return _answered(qid, tuple(value))
        return _answered(qid, value) if isinstance(value, str) else None

    return read


def approval(prompt: ApprovalPrompt) -> Card:
    """An approval card. `detail` is what will run (a command line), `title` why it asks."""
    command, description = prompt.detail, prompt.title
    options = tuple(PermissionOption(option_id=option, kind=kind, name=name) for option, kind, name in _OPTIONS
                    if DECISIONS[option] in prompt.choices and _offered(option, prompt.choices))
    call = ToolCallUpdate(
        tool_call_id=f"perm-check-{prompt.id}", title=f"{description}: {command}" if description else command,
        kind="execute", status="pending",
        content=[text_content(f"{description}\n$ {command}" if description else f"$ {command}")],
        raw_input={"command": command, "description": description})
    return Card(call, options, _read_approval(options))


def _offered(option: str, choices: tuple[str, ...]) -> bool:
    """A gate that asks every time (no session scope) offers allow once and deny only."""
    once_only = "session" not in choices
    return option in ("allow_once", "deny") or not once_only


def clarify(session: str, prompt: ClarifyPrompt, *, form: bool) -> tuple[Question, ...]:
    """One dialog per question, asked in order; each reads into an answer for its own id."""
    return tuple(_clarify_one(session, q, form=form, card=f"clarify-{prompt.id}" + (f"-{q.id}" if i else ""))
                 for i, q in enumerate(prompt.questions))


def _clarify_one(session: str, q: ClarifyQuestion, *, form: bool, card: str) -> Question:
    if form:
        schema: dict[str, Json] = {"type": "string", "enum": list(q.choices)} if q.choices else {"type": "string"}
        if q.choices and q.multi_select:
            schema = {"type": "array", "items": schema}
        return Form({"sessionId": session, "mode": "form", "message": q.question,
                     "requestedSchema": {"type": "object", "properties": {"answer": schema}, "required": ["answer"]}},
                    _read_form(q.id))
    options = tuple(PermissionOption(option_id=f"choice-{i}", kind="allow_once", name=c) for i, c in enumerate(q.choices))
    options += (PermissionOption(option_id=SKIP, kind="reject_once", name="Skip"),)
    answers = {f"choice-{i}": c for i, c in enumerate(q.choices)} | {SKIP: ""}
    call = ToolCallUpdate(tool_call_id=card, title=q.question, kind="other", status="pending",
                          content=[text_content(q.question)],
                          raw_input={"question": q.question, "choices": list(q.choices)})
    return Card(call, options, _read_card(q.id, answers))


def merged(answers: list[Answer]) -> Answer:
    """The answers of one prompt's dialogs as its one answer (clarify answers join by question id)."""
    if len(answers) == 1 or not all(isinstance(a, ClarifyAnswer) for a in answers):
        return answers[0]
    joined: dict[str, str | tuple[str, ...] | None] = {}
    for answer in answers:
        assert isinstance(answer, ClarifyAnswer)
        joined.update(answer.answers)
    return ClarifyAnswer(answers=joined)


def allowed(card: Card, reply: RequestPermissionResponse) -> bool:
    """Whether the editor chose one of the card's allow options."""
    chosen = _chosen(reply)
    return any(o.option_id == chosen and o.kind.startswith("allow") for o in card.options)


def closed_card(card: Card, *, allowed: bool) -> ToolCallProgress:
    """The update that closes the card: `completed` for an allow, `failed` otherwise."""
    return ToolCallProgress(session_update="tool_call_update", tool_call_id=card.tool_call.tool_call_id,
                            status="completed" if allowed else "failed")


def form_elicitation(initialize: Json) -> bool:
    """Whether the editor renders `elicitation/create` forms: it says so by the presence of
    `elicitation.form` in its capabilities (v1 `clientCapabilities`, v2 `capabilities`)."""
    if not isinstance(initialize, dict):
        return False
    for key in ("clientCapabilities", "capabilities"):
        capabilities = initialize.get(key)
        elicitation = capabilities.get("elicitation") if isinstance(capabilities, dict) else None
        if isinstance(elicitation, dict) and elicitation.get("form") is not None:
            return True
    return False
