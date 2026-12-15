"""`/compress here [N]`: summarize the conversation up to its last N exchanges, which stay verbatim, and
`/compress --preview`: say what a compaction would take, changing nothing (`main`'s
hermes_cli/partial_compress.py, agent/conversation_compression_manual.py).

Exchanges are counted by the person's rows, so the verbatim tail starts on one and the summarized head
followed by it keeps the turns alternating. A split that would keep everything (no earlier row, or no row
of the person at all) falls back to compacting the whole conversation.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from hermes.agent.compaction.row_kinds import Entry
from hermes.agent.conversation.parts import AssistantMessage, UserMessage

DEFAULT_KEEP = 2                       # exchanges kept when `here` names no count
MAX_KEEP = 100                         # a fat-fingered `here 9999` clamps instead of keeping everything


def boundary(rows: Sequence[Mapping[str, Any]], keep: int) -> int:
    """Where the verbatim tail starts: the earliest of the last *keep* rows the person sent; 0 when the split
    would keep everything (compact the whole conversation instead)."""
    seen, found = 0, 0
    for index in range(len(rows) - 1, -1, -1):
        if rows[index].get("role") == "user":
            found, seen = index, seen + 1
            if seen >= max(keep, 1):
                break
    return found


def rejoin(head: Sequence[Entry], tail: Sequence[Entry]) -> tuple[Entry, ...]:
    """The summarized head, then the verbatim tail. Where both sides of the seam would be the same speaker, an
    empty row of the other goes between them (`main` joins two plain texts into one row instead; the
    compacted head never ends on the person's row before a tail, which starts on one)."""
    if not head or not tail:
        return (*head, *tail)
    last, first = head[-1].role, tail[0].role
    if last == first and last in ("user", "assistant"):
        bridge = Entry({"role": "assistant", "content": ""}, AssistantMessage(())) if first == "user" else \
            Entry({"role": "user", "content": ""}, UserMessage(()))
        return (*head, bridge, *tail)
    return (*head, *tail)


@dataclass(frozen=True, slots=True)
class Preview:
    """What `/compress` would do now (`main`'s `summarize_compress_preview`)."""

    total: int                         # rows in the conversation
    compressed: int                    # rows the summary would take
    kept: int                          # rows kept verbatim after it (`here`)
    tokens: int                        # the request's size now, estimated
    asked_partial: bool                # `here [N]` was asked for
    keep: int                          # its N

    @property
    def partial(self) -> bool:
        return self.kept > 0

    def lines(self, focus: str | None) -> tuple[str, ...]:
        """`main`'s preview report, line by line."""
        boundary_line = (
            f"Boundary: keeping the last {self.keep} exchange(s) ({self.kept} message(s)) verbatim." if self.partial
            else "Boundary: 'here' split would keep everything — falling back to full compression."
            if self.asked_partial else None)
        return ("Preview — no changes made.",
                f"Would compress {self.compressed} of {self.total} message(s) "
                f"(~{self.tokens:,} tokens currently in context).",
                *((boundary_line,) if boundary_line else ()),
                *((f'Focus topic: "{focus}"',) if focus else ()),
                "Run the command again without --preview to apply.")


def preview(rows: Sequence[Mapping[str, Any]], tokens: int, keep: int | None) -> Preview:
    split = boundary(rows, keep) if keep is not None else 0
    return Preview(len(rows), split or len(rows), len(rows) - split if split else 0, tokens, keep is not None,
                   keep if keep is not None else DEFAULT_KEEP)
