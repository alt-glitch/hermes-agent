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
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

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
PERMISSION = "session/request_permission"
SKIP = "skip"

# Option id -> the decision it stands for; ids are stable whichever subset is offered.
DECISIONS: dict[str, ApprovalDecision] = {"allow_once": "once", "allow_session": "session",
                                          "allow_always": "always", "deny": "deny", "deny_always": "deny"}
_OPTIONS = (("allow_once", "allow_once", "Allow once"), ("allow_session", "allow_always", "Allow for session"),
            ("allow_always", "allow_always", "Allow always"), ("deny", "reject_once", "Deny"),
            ("deny_always", "reject_always", "Deny always"))


@dataclass(frozen=True, slots=True)
class Question:
    """One dialog to put to the editor and how to read its reply."""

    method: str
    params: dict[str, Json]
    read: Callable[[Json], Answer | None]
    """The answer a reply gives, or None when it gives none (dismissed, unknown option)."""
    card: str | None = None
    """The pending tool call the dialog shows, closed once it settles (None for a form)."""
    options: tuple[dict[str, Json], ...] = ()


def _read_approval(options: tuple[dict[str, Json], ...]) -> Callable[[Json], Answer | None]:
    offered = {o["optionId"] for o in options}

    def read(reply: Json) -> Answer | None:
        chosen = _chosen(reply)
        return ApprovalAnswer(decision=DECISIONS[chosen]) if chosen in offered and chosen is not None else None

    return read


def _answered(qid: str, value: str | tuple[str, ...]) -> ClarifyAnswer:
    return ClarifyAnswer(answers={qid: value})


def _read_card(qid: str, answers: dict[str, str]) -> Callable[[Json], Answer | None]:
    def read(reply: Json) -> Answer | None:
        chosen = _chosen(reply)
        # A dismissed card is the Skip a form decline sends; only an unknown option is no answer.
        if chosen is None:
            return _answered(qid, "") if _outcome(reply) == "cancelled" else None
        text = answers.get(chosen)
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


def approval(session: str, prompt: ApprovalPrompt) -> Question:
    """An approval card. `detail` is what will run (a command line), `title` why it asks."""
    command, description = prompt.detail, prompt.title
    options = tuple({"optionId": option, "kind": kind, "name": name} for option, kind, name in _OPTIONS
                    if DECISIONS[option] in prompt.choices and _offered(option, prompt.choices))
    card = f"perm-check-{prompt.id}"
    call = {"toolCallId": card, "title": f"{description}: {command}" if description else command, "kind": "execute",
            "status": "pending",
            "content": [text_content(f"{description}\n$ {command}" if description else f"$ {command}")],
            "rawInput": {"command": command, "description": description}}
    return Question(PERMISSION, {"sessionId": session, "toolCall": call, "options": list(options)},
                    _read_approval(options), card, options)


def _offered(option: str, choices: tuple[str, ...]) -> bool:
    """A gate that asks every time (no session scope) offers allow once and deny only."""
    once_only = "session" not in choices
    return option in ("allow_once", "deny") or not once_only


def clarify(session: str, prompt: ClarifyPrompt, *, form: bool) -> tuple[Question, ...]:
    """One dialog per question, asked in order; each reads into an answer for its own id."""
    return tuple(_clarify_one(session, prompt, q, form=form, card=f"clarify-{prompt.id}" + (f"-{q.id}" if i else ""))
                 for i, q in enumerate(prompt.questions))


def _clarify_one(session: str, prompt: ClarifyPrompt, q: ClarifyQuestion, *, form: bool, card: str) -> Question:
    if form:
        schema: dict[str, Json] = {"type": "string", "enum": list(q.choices)} if q.choices else {"type": "string"}
        if q.choices and q.multi_select:
            schema = {"type": "array", "items": schema}
        return Question(ELICITATION, {"sessionId": session, "mode": "form", "message": q.question,
                                      "requestedSchema": {"type": "object", "properties": {"answer": schema},
                                                          "required": ["answer"]}}, _read_form(q.id))
    options = tuple({"optionId": f"choice-{i}", "kind": "allow_once", "name": c} for i, c in enumerate(q.choices))
    options += ({"optionId": SKIP, "kind": "reject_once", "name": "Skip"},)
    answers = {f"choice-{i}": c for i, c in enumerate(q.choices)} | {SKIP: ""}
    call = {"toolCallId": card, "title": q.question, "kind": "other", "status": "pending",
            "content": [text_content(q.question)], "rawInput": {"question": q.question, "choices": list(q.choices)}}
    return Question(PERMISSION, {"sessionId": session, "toolCall": call, "options": list(options)},
                    _read_card(q.id, answers), card, options)


def merged(answers: list[Answer]) -> Answer:
    """The answers of one prompt's dialogs as its one answer (clarify answers join by question id)."""
    if len(answers) == 1 or not all(isinstance(a, ClarifyAnswer) for a in answers):
        return answers[0]
    joined: dict[str, str | tuple[str, ...] | None] = {}
    for answer in answers:
        assert isinstance(answer, ClarifyAnswer)
        joined.update(answer.answers)
    return ClarifyAnswer(answers=joined)


def closed_card(question: Question, reply: Json) -> dict[str, Json] | None:
    """The update that closes the card: `completed` for an allow, `failed` otherwise."""
    if question.card is None:
        return None
    chosen = _chosen(reply)
    allowed = any(o["optionId"] == chosen and str(o["kind"]).startswith("allow") for o in question.options)
    return {"sessionUpdate": "tool_call_update", "toolCallId": question.card,
            "status": "completed" if allowed else "failed"}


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


def _outcome(reply: Json) -> str | None:
    outcome = reply.get("outcome") if isinstance(reply, dict) else None
    return outcome.get("outcome") if isinstance(outcome, dict) else None


def _chosen(reply: Json) -> str | None:
    outcome = reply.get("outcome") if isinstance(reply, dict) else None
    if not isinstance(outcome, dict) or outcome.get("outcome") != "selected":
        return None
    return outcome.get("optionId") if isinstance(outcome.get("optionId"), str) else None
