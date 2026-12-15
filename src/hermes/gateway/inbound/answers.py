"""A chat's message against the question its conversation is asking; a typed reply to a clarify question read as
`main` reads it.

`main` (`approval/clarify_gateway.py` `_coerce_text_response_detailed`, with `_match_label`,
`_split_tokens` and `_selection_attempt_tokens`): an open question takes any text; "skip" skips; a whole
number picks that choice; a choice's own words pick it (any case, without the "(Recommended)" mark); a
multi-select question takes "1,3", "1 3" or "staging, prod", and one bad item refuses the whole reply. A
reply shaped like a selection that picks nothing (an out-of-range number) leaves the question waiting
for another try; any other prose on a question with choices is not an answer at all: the chat moved on
(the gateway withdraws the question and the message takes over the turn).
"""

import enum
from dataclasses import dataclass

from hermes.rpc.types import ClarifyQuestion
from hermes.tools.questions.clarify import unmarked

SKIP_WORD = "skip"


class Answered(enum.Enum):
    """What a chat's message did to the question its conversation is asking."""

    YES = "yes"             # it answered (or was refused, or waits for a retry): nothing more to do
    NO = "no"               # it is no answer: an ordinary message
    MOVED_ON = "moved_on"   # it withdrew the question it does not answer and takes over the turn (`main`)


@dataclass(frozen=True, slots=True)
class Picked:
    """The answer: a choice or free text, several for a multi-select question; None skips the question."""

    value: str | tuple[str, ...] | None


@dataclass(frozen=True, slots=True)
class Retry:
    """Shaped like a selection, but it picks nothing: the question waits for another reply."""


@dataclass(frozen=True, slots=True)
class Prose:
    """Not an answer to this question: the chat said something else."""


type Read = Picked | Retry | Prose


def read(question: ClarifyQuestion, reply: str) -> Read:
    text = reply.strip()
    skip = text.casefold() == SKIP_WORD
    choices = question.choices
    if not choices:
        return Picked(None if skip else text)
    if question.multi_select:
        picked: str | tuple[str, ...] | None = _several(choices, text)
        shaped = _selection_tokens(text, choices) is not None
    else:
        shaped = _is_int(text)
        index = int(text) - 1 if shaped else -1
        picked = choices[index] if 0 <= index < len(choices) else _label(text, choices)
    if picked is not None:
        return Picked(picked)
    if skip:
        return Picked(None)
    return Retry() if shaped else Prose()


def _label(text: str, choices: tuple[str, ...]) -> str | None:
    wanted = unmarked(text).casefold()
    return next((choice.strip() for choice in choices if unmarked(choice).casefold() == wanted), None)


def _tokens(text: str) -> list[str] | None:
    """Comma-separated items, or space-separated whole numbers ("1 3"); None for anything else."""
    if "," in text:
        return [token.strip() for token in text.split(",") if token.strip()]
    parts = text.split()
    return parts if len(parts) > 1 and all(part.isdigit() for part in parts) else None


def _is_int(text: str) -> bool:
    try:
        int(text)
    except ValueError:
        return False
    return True


def _selection_tokens(text: str, choices: tuple[str, ...]) -> list[str] | None:
    """The items when *text* looks like a typed selection; None for prose. A comma list's items may run as
    long as the longest choice."""
    if not text:
        return None
    tokens = _tokens(text)
    if tokens is None:
        return [text] if text.removeprefix("-").isdigit() or _is_int(text) else None
    if "," not in text or not tokens:
        return tokens or None
    longest = max(1, max((len(choice.split()) for choice in choices), default=1))
    return tokens if all(token.isdigit() or len(token.split()) <= longest for token in tokens) else None


def _several(choices: tuple[str, ...], text: str) -> tuple[str, ...] | None:
    if not text:
        return None
    tokens = _tokens(text)
    selected: list[str] = []
    for token in [text] if tokens is None else tokens:
        if token.isdigit():
            index = int(token) - 1
            label = choices[index].strip() if 0 <= index < len(choices) else None
        else:
            label = _label(token, choices)
        if label is None:
            return None
        if label not in selected:
            selected.append(label)
    return tuple(selected) or None
