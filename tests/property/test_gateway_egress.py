"""GD-06 (an ambiguous write produces a double or a lost final) and GD-07 (a split send that fails
part-way re-sends the head or drops the tail), over `hermes.gateway.delivery.writes.Reply` writing to the
loopback platform, whose chat log is the truth of what the user sees.

Each write the reply makes fares as the test says: OK; refused; unknown but it landed (a timeout
after the platform wrote it); unknown and lost. A reply streams previews of a growing text, then
shows its final text, and is asked again after a failure (the retry a caller makes).

Invariants: an unmarked part is never shown twice, so a retry never re-sends the head; a part may
appear twice only when one copy is marked as a possible duplicate; when `show` reports success
the chat shows every part of the final exactly once (ignoring marked copies); with every write OK,
the chat shows exactly the final's parts.

Baseline counterexample (GD-06, `notes/bugclasses/gateway-delivery.md`): deltas `["alpha ",
"alpha "]`, outcomes `[send ok, edit unknown-landed, edit refused]`: `main` shows
`['alpha alpha ', 'alpha ']` and claims a certain delivery. The `@example` is that schedule.
"""
from __future__ import annotations

import asyncio
from collections import Counter

from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes.gateway import ChatRef, ChatType, Length, Outbound, Outcome, ReplyTarget, SendResult
from hermes.gateway.delivery.writes import POSSIBLE_DUPLICATE, Lane, Reply
from hermes.gateway.platforms.loopback import LoopbackAdapter

FATES = st.sampled_from(["ok", "refused", "landed", "lost"])
WORDS = st.lists(st.sampled_from(["alpha ", "beta\n", "gamma ", "```py\nx = 1\n```\n", "δ ", "word "]),
                 min_size=1, max_size=40)


def _script(fates: list[str]):
    queue = list(fates)

    def fate(_op: str, _out: Outbound) -> Outcome | SendResult | None:
        kind = queue.pop(0) if queue else "ok"
        return {"ok": None, "refused": Outcome.REFUSED, "landed": SendResult.unknown("landed"),
                "lost": Outcome.UNKNOWN}[kind]

    return fate


async def _no_wait(_seconds: float) -> None:
    return None


def _run(words: list[str], max_len: int, fates: list[str], retries: int, edit: bool) -> tuple[list[str], Reply, bool,
                                                                                              list[str]]:
    adapter = LoopbackAdapter(max_len=max_len, edit=edit, fate=_script(fates))
    reply = Reply(Lane(adapter, sleep=_no_wait), ReplyTarget(ChatRef("loopback", "c", ChatType.DM)), key="r")

    async def go() -> bool:
        text = ""
        for word in words[:-1]:
            text += word
            await reply.show(text + " ▉", final=False)
        final = text + words[-1]
        ok = await reply.show(final, final=True)
        for _ in range(retries):
            if ok:
                break
            ok = await reply.show(final, final=True)
        return ok

    ok = asyncio.run(go())
    wanted = reply.lane.cut("".join(words))
    return [m.text for m in adapter.chat.messages.values()], reply, ok, wanted


@settings(max_examples=300, deadline=None)
@given(WORDS, st.sampled_from([40, 60, 120, 4096]), st.lists(FATES, max_size=12), st.integers(0, 3), st.booleans())
@example(["alpha ", "alpha "], 60, ["ok", "landed", "refused"], 1, True)
def test_each_part_shown_once_unless_marked(words, max_len, fates, retries, edit) -> None:
    shown, reply, ok, wanted = _run(words, max_len, fates, retries, edit)
    final_parts = [text for text in shown if not text.endswith(" ▉")]
    unmarked = Counter(text for text in final_parts if not text.startswith(POSSIBLE_DUPLICATE))
    assert all(count == 1 for count in unmarked.values()), unmarked
    if any(text.startswith(POSSIBLE_DUPLICATE) for text in shown):
        assert reply.uncertain
    if ok:
        visible = Counter(text.removeprefix(POSSIBLE_DUPLICATE) for text in final_parts)
        assert all(visible[part] >= 1 for part in wanted), (wanted, shown)


@settings(max_examples=200, deadline=None)
@given(WORDS, st.sampled_from([40, 60, 120, 4096]), st.booleans())
def test_clean_writes_show_exactly_the_final(words, max_len, edit) -> None:
    shown, _reply, ok, wanted = _run(words, max_len, [], 0, edit)
    assert ok
    assert shown == wanted


TEXT = st.lists(st.sampled_from(["word ", "漢字", "😀", "\n", "```\ncode\n```\n", "é", "x" * 37]), max_size=200).map("".join)


@settings(max_examples=200, deadline=None)
@given(TEXT, st.sampled_from(list(Length)), st.integers(80, 400))
@example("漢字" * 300, Length.UTF8, 100)
def test_every_part_fits_in_the_platforms_own_unit(text: str, length: Length, max_len: int) -> None:
    """GD-01 per length unit: each cut part, numbered, fits `max_len` counted as the platform counts
    (characters, UTF-16 units, UTF-8 bytes: Matrix's homeserver caps bytes, `main` adapter.py:293)."""
    count = {Length.CHARS: len, Length.UTF16: lambda t: len(t.encode("utf-16-le")) // 2,
             Length.UTF8: lambda t: len(t.encode("utf-8"))}[length]
    lane = Lane(LoopbackAdapter(max_len=max_len, length=length))
    for part in lane.cut(text):
        assert count(part) <= max_len, (length, part)
