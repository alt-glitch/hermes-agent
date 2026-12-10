"""`clarify`: one to five questions to the user in one call, answered through `ToolContext.ask`.

The result the model reads is `{"responses": [...], "outcome", "notice"?}` in question order;
each response echoes the question and the choices offered, with `status` answered, skipped or
unanswered and `user_response` null unless answered. The first of two or more choices is shown
marked "(Recommended)" (the schema asks for the best one first); the mark never reaches the result.
"""
from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

from hermes.tools.ask import Clarify, ClarifyQuestion, ClarifyReply, NoReply, Outcome
from hermes.tools.dispatch import tool_error
from hermes.tools.types import ToolContext

MAX_QUESTIONS, MAX_CHOICES, MAX_CHOICE_CHARS = 5, 4, 8000
RECOMMENDED = "(Recommended)"
_UNAVAILABLE = "Clarify tool is not available in this execution context."
_SHAPE = "Pass questions=[{question, choices?, multi_select?}]; a single question is a one-entry array."


def clarify(args: Mapping[str, Any], ctx: ToolContext) -> str:
    parsed = _questions(args.get("questions"))
    if isinstance(parsed, str):
        return tool_error(parsed)
    if ctx.ask is None:
        return tool_error(_UNAVAILABLE)
    offered = [choices for _text, (choices, _multi) in parsed]
    question = Clarify(tuple(ClarifyQuestion(f"q{i}", text, _recommended(choices), multi)
                             for i, (text, (choices, multi)) in enumerate(parsed)))
    try:
        reply = ctx.ask(question)
    except Exception as error:  # a host bug ends this call, not the turn
        return tool_error(f"Failed to get user input: {error}")
    answers = reply.answers if isinstance(reply, ClarifyReply) else {}
    responses = [_response(q, choices, answers) for q, choices in zip(question.questions, offered, strict=True)]
    result: dict[str, object] = {"responses": responses, "outcome": _outcome(reply)}
    if isinstance(reply, NoReply) and reply.notice:
        result["notice"] = reply.notice
    return json.dumps(result, ensure_ascii=False)


def _questions(raw: object) -> list[tuple[str, tuple[tuple[str, ...], bool]]] | str:
    """Validated `(text, (choices, multi_select))` per question, or the error the model reads."""
    if not isinstance(raw, list) or not raw:
        return f"questions must be a non-empty array. {_SHAPE}"
    if len(raw) > MAX_QUESTIONS:
        return f"questions supports at most {MAX_QUESTIONS} items."
    out: list[tuple[str, tuple[tuple[str, ...], bool]]] = []
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            return f"questions[{index}] must be an object. {_SHAPE}"
        text = str(item.get("question") or "").strip()
        if not text:
            return f"questions[{index}].question must be non-empty text."
        choices = item.get("choices")
        cleaned: tuple[str, ...] = ()
        if choices is not None:
            if not isinstance(choices, list) or not all(isinstance(c, str) for c in choices):
                return f"questions[{index}].choices must be a list of strings."
            for pos, choice in enumerate(choices):
                if len(choice.strip()) > MAX_CHOICE_CHARS:
                    return (f"questions[{index}].choices[{pos}] is {len(choice.strip())} characters; the limit is "
                            f"{MAX_CHOICE_CHARS}. Move detail into the question text and resend.")
            cleaned = tuple(c.strip() for c in choices if c.strip())[:MAX_CHOICES]
            if choices and not cleaned:
                return (f"questions[{index}].choices has {len(choices)} entries but all are blank. "
                        "Send real labels, or omit choices to ask open-ended.")
        out.append((text, (cleaned, bool(item.get("multi_select")) and bool(cleaned))))
    return out


def _recommended(choices: tuple[str, ...]) -> tuple[str, ...]:
    if len(choices) < 2 or _unmarked(choices[0]) != choices[0]:
        return choices
    return (f"{choices[0]} {RECOMMENDED}", *choices[1:])


def _unmarked(text: str) -> str:
    stripped = str(text).strip()
    if stripped.casefold().endswith(RECOMMENDED.casefold()):
        return stripped[:-len(RECOMMENDED)].strip()
    return stripped


def _response(question: ClarifyQuestion, offered: Sequence[str],
              answers: Mapping[str, str | tuple[str, ...] | None]) -> dict[str, object]:
    raw = answers.get(question.id)
    value = _clean(raw, question.multi_select) if raw not in (None, "") else None
    status = "answered" if value else ("skipped" if question.id in answers else "unanswered")
    return {"question": question.question, "choices_offered": list(offered) or None, "status": status,
            "user_response": value or None}


def _clean(raw: str | tuple[str, ...] | None, multi: bool) -> str | list[str]:
    """The answer without presentation: no recommendation mark; a multi-select answer is a list
    (sent as a list, a JSON array, or one typed answer)."""
    if not multi:
        return _unmarked(raw if isinstance(raw, str) else ", ".join(raw or ()))
    items: Sequence[object]
    if isinstance(raw, str):
        try:
            decoded = json.loads(raw)
        except ValueError:
            decoded = None
        items = decoded if isinstance(decoded, list) else [raw]
    else:
        items = raw or ()
    return [_unmarked(str(item)) for item in items if str(item).strip()]


def _outcome(reply: object) -> str:
    if isinstance(reply, NoReply) and reply.outcome is not Outcome.ANSWERED:
        return reply.outcome.value
    return "submitted"
