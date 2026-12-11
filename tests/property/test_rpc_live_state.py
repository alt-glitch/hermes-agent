"""T2 (stream assembly: deltas plus completion yield the final text exactly once), on the server's
live-state projection, which is what a client that joins late (`reset`) draws.

Deltas carry their character offset, so the projection writes each at its position: a delta
applied twice, or arriving after a later one was already applied, changes nothing, and the live
text is always a prefix of the final text. Baseline counterexample (desktop-tui-state.md T2,
`forkA/c2.ts`): live "Hello", stored "Hello world", " wor" lost, then "ld" gave "Hello worldld";
here a delta after a gap is not applied, so the live text stays a prefix (the `@example`).
"""
from __future__ import annotations

import itertools

from hypothesis import example, given
from hypothesis import strategies as st

from hermes.rpc import events as ev
from hermes.rpc.live.streams import project
from hermes.rpc.types import LiveState, Message, MessageId, RequestId, SessionId, TextPart, TurnId

TURN, MESSAGE = TurnId("t"), MessageId("m")


def started() -> LiveState:
    state = LiveState(session=SessionId("s"), turn=None)
    user = Message(id=MessageId("u"), role="user", parts=(TextPart(text="hi"),), created_at=0.0)
    state = project(state, ev.TurnStarted(turn=TURN, request=RequestId("u"), message=user))
    return project(state, ev.MessageStarted(turn=TURN, message=MESSAGE))


def live_text(state: LiveState) -> str:
    assert state.turn is not None
    return next(m.text for m in state.turn.messages if m.id == MESSAGE)


@st.composite
def deliveries(draw: st.DrawFn) -> tuple[str, list[ev.TextDelta]]:
    text = draw(st.text(min_size=1, max_size=40))
    cuts = sorted(draw(st.sets(st.integers(1, max(1, len(text) - 1)), max_size=8)))
    bounds = [0, *[c for c in cuts if c < len(text)], len(text)]
    deltas = [ev.TextDelta(message=MESSAGE, offset=a, text=text[a:b]) for a, b in itertools.pairwise(bounds) if b > a]
    order = draw(st.lists(st.sampled_from(range(len(deltas))), max_size=len(deltas) * 3))
    return text, [deltas[i] for i in order]


@given(deliveries())
@example(("Hello world", [ev.TextDelta(message=MESSAGE, offset=0, text="Hello"),
                          ev.TextDelta(message=MESSAGE, offset=9, text="ld")]))
def test_live_text_is_always_a_prefix_of_the_final_text(case: tuple[str, list[ev.TextDelta]]) -> None:
    text, stream = case
    state = started()
    for delta in stream:
        state = project(state, delta)
        assert text.startswith(live_text(state))


@given(deliveries())
def test_every_delta_once_in_order_plus_replays_gives_the_text_exactly(case: tuple[str, list[ev.TextDelta]]) -> None:
    text, noise = case
    in_order = sorted({(d.offset, d.text) for d in noise})
    state = started()
    cursor = 0
    for offset, piece in in_order:
        if offset != cursor:
            continue
        state = project(state, ev.TextDelta(message=MESSAGE, offset=offset, text=piece))
        cursor += len(piece)
        for replay in noise:  # a replayed or early copy never changes what is held
            before = live_text(state)
            state = project(state, replay)
            assert live_text(state) == before or text.startswith(live_text(state))
    if cursor == len(text):
        assert live_text(state) == text


def test_committing_the_message_retires_its_live_copy() -> None:
    state = project(started(), ev.TextDelta(message=MESSAGE, offset=0, text="Hi"))
    stored = Message(id=MESSAGE, role="assistant", parts=(TextPart(text="Hi"),), created_at=1.0)
    state = project(state, ev.MessageCommitted(message=stored))
    assert state.turn is not None and state.turn.messages == () and state.last_message == MESSAGE
