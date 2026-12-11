"""Patterns compiled on first use, so importing the package compiles nothing."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator


class Lazy:
    """A regular expression compiled the first time it is used."""

    __slots__ = ("_compiled", "flags", "pattern")

    def __init__(self, pattern: str, flags: int = 0) -> None:
        self.pattern, self.flags = pattern, flags
        self._compiled: re.Pattern[str] | None = None

    @property
    def rx(self) -> re.Pattern[str]:
        if self._compiled is None:
            self._compiled = re.compile(self.pattern, self.flags)
        return self._compiled

    def match(self, s: str, pos: int = 0) -> re.Match[str] | None:
        return self.rx.match(s, pos)

    def fullmatch(self, s: str) -> re.Match[str] | None:
        return self.rx.fullmatch(s)

    def search(self, s: str, pos: int = 0) -> re.Match[str] | None:
        return self.rx.search(s, pos)

    def findall(self, s: str) -> list[str]:
        return self.rx.findall(s)

    def finditer(self, s: str) -> Iterator[re.Match[str]]:
        return self.rx.finditer(s)

    def sub(self, repl: str | Callable[[re.Match[str]], str], s: str) -> str:
        return self.rx.sub(repl, s)


def lazy(pattern: str, flags: int = 0) -> Lazy:
    return Lazy(pattern, flags)
