"""What every adapter that draws an approval card in its own markup shares (`main`'s
`gateway/platforms/base_exec_approval.py`): the fence that a command's own backticks cannot close, and
the cut that keeps a part of the card within its platform's budget, measured as that platform counts.
"""

import re
from collections.abc import Callable

CUT = "..."


def fence(command: str) -> str:
    """A backtick fence longer than any backtick run in *command* (`main`'s `code_fence`): the command
    cannot close it early."""
    return "`" * max(3, max((len(run) for run in re.findall(r"`+", command)), default=0) + 1)


def fit(text: str, budget: int, measure: Callable[[str], int] = len) -> str:
    """*text*, or its longest prefix whose *measure* is at most *budget*, with `...` after it (outside the
    budget) when cut (`main`'s `fit_prefix`)."""
    if measure(text) <= budget:
        return text
    low, high = 0, len(text)
    while low < high:
        middle = (low + high + 1) // 2
        low, high = (middle, high) if measure(text[:middle]) <= budget else (low, middle - 1)
    return text[:low] + CUT
