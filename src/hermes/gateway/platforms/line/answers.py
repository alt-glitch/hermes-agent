"""Answers held behind LINE's "Get answer" button.

A reply token is free but single-use and lives about a minute; a push costs from the channel's
monthly quota. When a turn runs past the threshold while the message's reply token is still good,
the token is spent on a bubble with a postback button, and the answer, when it comes, is held here
instead of pushed; the user's tap brings a fresh token that delivers it for free.

One answer per button: PENDING (button shown, turn running) -> READY (answer held) -> DELIVERED
(shown by a tap). (`main` also moved a button to an error state when the user stopped the run; the
adapter is not told of a stop, so a tap then keeps answering "still thinking", reported.) A chat has
at most one open button; an answer arriving when the chat's button is no longer PENDING goes out on
the wire instead, so nothing is swallowed behind a dead button. Answers live in memory: a tap after
a restart is told the request expired.
"""
from __future__ import annotations

import enum
import uuid
from collections import OrderedDict
from dataclasses import dataclass

_KEPT = 1000


class State(enum.Enum):
    PENDING = "pending"
    READY = "ready"
    DELIVERED = "delivered"


_MOVES = {State.PENDING: frozenset({State.READY}), State.READY: frozenset({State.DELIVERED}),
          State.DELIVERED: frozenset()}


@dataclass(slots=True)
class Answer:
    chat: str
    state: State = State.PENDING
    text: str = ""


class Answers:
    def __init__(self) -> None:
        self._answers: OrderedDict[str, Answer] = OrderedDict()
        self._open: dict[str, str] = {}   # chat -> its button's request id

    def open(self, chat: str) -> str:
        request = str(uuid.uuid4())
        self._answers[request] = Answer(chat)
        self._open[chat] = request
        while len(self._answers) > _KEPT:
            self._answers.popitem(last=False)
        return request

    def has_button(self, chat: str) -> bool:
        return chat in self._open

    def close(self, chat: str) -> None:
        self._open.pop(chat, None)

    def _move(self, request: str, state: State, text: str | None = None) -> bool:
        answer = self._answers.get(request)
        if answer is None or state not in _MOVES[answer.state]:
            return False
        answer.state = state
        if text is not None:
            answer.text = text
        return True

    def hold(self, chat: str, text: str) -> str | None:
        """Keep *text* for the chat's open button: its request id, or None when the button is not
        waiting for an answer (the text then goes out on the wire, and the button is forgotten)."""
        request = self._open.get(chat)
        if request is None:
            return None
        if self._move(request, State.READY, text):
            return request
        self._open.pop(chat, None)
        return None

    def tapped(self, chat: str, request: str) -> Answer | None:
        """The answer a tap in *chat* asks for; None when it is unknown here or another chat's (a
        request id is a routing handle, not a capability)."""
        answer = self._answers.get(request)
        if answer is None or answer.chat != chat:
            if self._open.get(chat) == request:
                self._open.pop(chat, None)
            return None
        return answer

    def delivered(self, chat: str, request: str) -> None:
        if self._move(request, State.DELIVERED):
            self._open.pop(chat, None)
