"""The summarizer's input held to 160,000 characters.

The rows go to the summarizer as records (one text per row). When their total is over the cap, eight
evenly spaced runs of whole records are sent instead: the first starting at the oldest record, the last
ending at the newest, each about an eighth of the cap, every gap between them named by a marker that
counts what was left out and says where to recover it. A record longer than a run's share is cut in
the middle first, so one huge result cannot crowd out the rest. A previous summary over the cap keeps
its head and tail around a marker.
"""
from __future__ import annotations

from collections.abc import Sequence

from hermes.agent.compaction.policy import texts
from hermes.agent.compaction.row_kinds import elide_middle, marker

CAP = 160_000
_RUNS = 8
_SEP = "\n\n"

Run = tuple[int, int]                  # records [start, end)


def bound(text: str, cap: int = CAP) -> str:
    """*text* at most *cap* characters: 45% of the room from its head, the rest from its tail."""
    if len(text) <= cap:
        return text
    cut = _SEP + texts()["summarizer"]["cut"] + _SEP
    omitted = len(text)
    for _ in range(2):  # the marker's width depends on the count it states
        room = max(cap - len(cut.format(omitted=omitted)), 0)
        head = int(room * 0.45)
        tail = room - head
        omitted = max(len(text) - head - tail, 0)
    return text[:head].rstrip() + cut.format(omitted=omitted) + (text[-tail:].lstrip() if tail else "")


def _gap(**counts: int) -> str:
    return _SEP + texts()["summarizer"]["gap"].format(**counts) + _SEP


def _fit(record: str, limit: int) -> str:
    if len(record) <= limit:
        return record
    reserve = len(marker(len(record), len(record)))
    if limit <= reserve:
        return record[:limit]
    head = (limit - reserve) // 2
    return elide_middle(record, head, limit - reserve - head)


def _merged(runs: Sequence[Run]) -> list[Run]:
    out: list[Run] = []
    for start, end in runs:
        if out and start <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], end))
        else:
            out.append((start, end))
    return out


def sample(records: Sequence[str], cap: int = CAP) -> list[tuple[int, list[str]]]:
    """The runs of records to send, each `(index of its first record, the records as sent)`."""
    total = sum(map(len, records)) + len(_SEP) * (len(records) - 1)
    if not records or total <= cap:
        return [(0, list(records))] if records else []
    n = min(_RUNS, len(records))
    widest = len(_gap(first=len(records), last=len(records), elided=total))
    share = max(1, max(cap - widest * (n - 1), 1) // n)
    shown = [_fit(r, share) for r in records]
    runs = _merged([_run(shown, round(i * len(records) / n), share, last=i == n - 1) for i in range(n)])
    runs = _widened(records, shown, runs, cap)
    return [(start, shown[start:end]) for start, end in runs]


def _run(shown: Sequence[str], start: int, share: int, *, last: bool) -> Run:
    """Whole records from *start* forward up to *share* characters; the last run ends at the newest
    record and grows backward."""
    if last:
        end = len(shown)
        start, size = end - 1, len(shown[end - 1])
        while start > 0 and size + len(_SEP) + len(shown[start - 1]) <= share:
            start -= 1
            size += len(_SEP) + len(shown[start])
        return start, end
    end, size = start, 0
    while end < len(shown) and (size == 0 or size + len(shown[end]) + len(_SEP) <= share):
        size += len(shown[end]) + (len(_SEP) if end > start else 0)
        end += 1
    return start, end


def _length(records: Sequence[str], shown: Sequence[str], runs: Sequence[Run]) -> int:
    """The characters the runs come to as one text, gap markers included."""
    size, cursor = 0, 0
    for start, end in _merged(runs):
        if start > cursor:
            seps = start - cursor + (cursor > 0)
            elided = sum(map(len, records[cursor:start])) + len(_SEP) * seps
            size += len(_gap(first=cursor + 1, last=start, elided=elided))
        size += sum(map(len, shown[start:end])) + len(_SEP) * (end - start - 1)
        cursor = end
    return size


def _widened(records: Sequence[str], shown: Sequence[str], runs: list[Run], cap: int) -> list[Run]:
    """Spend what the greedy fill left under the cap on neighbouring whole records, one per run per
    round, newest run first (it grows backward, the others forward), never past the cap."""
    size, grew = _length(records, shown, runs), True
    while grew:
        grew = False
        for i in range(len(runs) - 1, -1, -1):
            start, end = runs[i]
            if i == len(runs) - 1:
                nxt, grown = start - 1, (start - 1, end)
                if nxt < (runs[i - 1][1] if i else 0):
                    continue
            else:
                nxt, grown = end, (start, end + 1)
                if nxt >= runs[i + 1][0]:
                    continue
            if size + len(_SEP) + len(shown[nxt]) > cap:
                continue
            runs[i] = grown
            # A gap's first index can gain a digit, widening its marker past the estimate above.
            if (new := _length(records, shown, runs)) > cap:
                runs[i] = (start, end)
                continue
            size, grew = new, True
    return _merged(runs)
