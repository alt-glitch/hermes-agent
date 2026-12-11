"""Large pastes: kept in a file under `<home>/pastes/`, shown in the draft as one placeholder line
`[Pasted text #N: K lines → PATH]`, and expanded back when the draft is sent.

A placeholder names its own file and carries a number no other paste of the process has, so
expansion is a left-to-right scan of the sent text: what the model receives is the draft as the
screen shows it with every placeholder replaced by its own paste, in screen order (bug class
T23: chips found by label text paired equal labels by insertion order instead).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

PLACEHOLDER = re.compile(r"\[Pasted text #\d+: \d+ lines → (.+?)\]")


def normalize(text: str) -> str:
    """Line endings as the draft keeps them."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


class Pastes:
    def __init__(self, folder: Path, *, lines: int = 5, chars: int = 2000,
                 now: Callable[[], datetime] = datetime.now) -> None:
        self.folder = folder
        self.lines = lines
        self.chars = chars
        self.count = 0
        self._now = now

    def over_threshold(self, text: str) -> bool:
        newlines = text.count("\n")
        return (self.lines > 0 and newlines >= self.lines) or (self.chars > 0 and len(text) >= self.chars)

    def collapse(self, text: str) -> str:
        """Keep *text* in its own file; the placeholder that stands for it in the draft."""
        self.count += 1
        self.folder.mkdir(parents=True, exist_ok=True)
        path = self.folder / f"paste_{self.count}_{self._now():%H%M%S}.txt"
        path.write_text(text, encoding="utf-8")
        return f"[Pasted text #{self.count}: {text.count(chr(10)) + 1} lines → {path}]"


def expand(draft: str) -> str:
    """*draft* with each placeholder replaced by the paste its file holds (a placeholder whose file
    is gone stays as typed)."""

    def body(match: re.Match[str]) -> str:
        try:
            return Path(match[1]).read_text(encoding="utf-8-sig")
        except OSError:
            return match[0]

    return PLACEHOLDER.sub(body, draft)
