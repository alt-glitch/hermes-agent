"""What every adapter that draws an approval card in its own markup shares (`main`'s
`gateway/platforms/base_exec_approval.py`): the fence that a command's own backticks cannot close, and
the cut that keeps a part of the card within its platform's budget, measured as that platform counts.
"""

import re
from collections.abc import Callable
from typing import Final

CUT = "..."
# gateway.exec_approval.truncated_full_above / truncated_deny_only: what a shortened preview says
FULL_ABOVE: Final = "Preview shortened: the full command ({total} characters) is in the message above."
DENY_ONLY: Final = ("Preview shortened ({total} characters) and the full command could not be shown here, so only "
                    "Deny is offered. Review it in the CLI or Desktop app.")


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


def fit_fenced(command: str, fit: Callable[[str], str]) -> tuple[str, str]:
    """`(shown, fence)`: the part of *command* a card shows and the fence around it (`main`'s `fit_fenced`).
    `fit(fence)` is the longest prefix that fits beside that fence; the fence is sized from what is shown, so a
    backtick run the cut drops cannot widen it, found by bisection (a wider fence only shortens the prefix)."""
    low, high = 3, len(fence(command))
    while low < high:
        middle = (low + high) // 2
        if len(fence(fit("`" * middle))) <= middle:
            high = middle
        else:
            low = middle + 1
    shown = fit("`" * low)
    return shown, fence(shown)
