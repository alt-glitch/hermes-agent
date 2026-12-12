"""Keep a degenerate model reply out of the next request (#86581, #112764)."""

import math
from collections import Counter

_WIDTH = 60
_COPIES = 5


def runaway(text: str) -> bool:
    """More than half distinct lines usually means a legitimate batch, even if
    all rows share the same long prefix. Be conservative before dropping text.
    """
    if len(text) < 400:
        return False
    lines = Counter(line for raw in text.splitlines() if (line := raw.strip()))
    total = lines.total()
    if total >= _COPIES and len(lines) * 2 > total:
        return False
    if any(count >= _COPIES and 2 * len(line) * count >= len(text) for line, count in lines.items()):
        return True
    return _frequent_phrase(text) or _long_cycle(text)


def _frequent_phrase(text: str) -> bool:
    """A single phrase covers half the reply, even with noise between copies."""
    threshold = max(_COPIES, math.ceil(len(text) / (2 * _WIDTH)))
    counts: dict[str, int] = {}
    for i in range(len(text) - _WIDTH + 1):
        phrase = text[i:i + _WIDTH]
        count = counts.get(phrase, 0) + 1
        if count >= threshold:
            return True
        counts[phrase] = count
    return False


def _long_cycle(text: str) -> bool:
    """A longer block can dominate without any one phrase being frequent.
    Probe at most 32 evenly spaced anchors and eight matches per anchor.
    """
    n = len(text)
    last = n - _WIDTH
    step = math.ceil(last / 31)
    rejected: list[tuple[int, int, int]] = []
    for start in (*range(0, last, step), last):
        anchor = text[start:start + _WIDTH]
        match = start
        for _ in range(8):
            match = text.find(anchor, match + 1)
            if match < 0:
                break
            period = match - start
            if _COPIES * period > n:
                break
            if any(lo <= start < hi and period % size == 0 for lo, hi, size in rejected):
                continue
            left, right = start, match + _WIDTH
            while left and text[left - 1] == text[left - 1 + period]:
                left -= 1
            while right < n and text[right] == text[right - period]:
                right += 1
            length = right - left
            if length >= _COPIES * period and 2 * length >= n:
                return True
            rejected.append((left, right, period))
    return False
