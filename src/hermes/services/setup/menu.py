"""The arrow-key single-choice menu every setup screen uses, as `main` draws it.

    Select provider:                       title, bold yellow
      ↑↓ navigate  ENTER/SPACE select ...  key hint, dim
                                           blank
     → (●) OpenRouter (...)                the cursor row (green, bold); ● marks the current choice

`Choice.pick` returns the chosen index, `BACK` (← with back enabled) or `CANCEL` (Esc, Ctrl+C). With
`searchable`, `/` opens a filter over the labels. Without a terminal curses can drive, a numbered
list is printed and a number is read instead.
"""

import contextlib
import enum
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any


class Nav(enum.Enum):
    BACK = "back"
    CANCEL = "cancel"


BACK, CANCEL = Nav.BACK, Nav.CANCEL
_ENTER, _ESC = (10, 13, 343), 27


@dataclass
class _Search:
    active: bool = False
    query: str = ""


def matches(labels: Sequence[str], query: str) -> list[int]:
    """Indices whose label holds every word of *query* as a case-blind subsequence, best first:
    a contiguous match before a scattered one, then catalog order."""
    words = query.lower().split()
    if not words:
        return list(range(len(labels)))
    scored = []
    for index, label in enumerate(labels):
        lower, score = label.lower(), 0
        for word in words:
            if word in lower:
                score += 2
            elif _subsequence(word, lower):
                score += 1
            else:
                break
        else:
            scored.append((-score, index))
    return [index for _score, index in sorted(scored)]


def _subsequence(word: str, text: str) -> bool:
    letters = iter(text)
    return all(ch in letters for ch in word)


@dataclass
class Choice:
    title: str
    labels: Sequence[str]
    selected: int = 0
    searchable: bool = False
    back: bool = False
    description: str = ""
    multi: bool = False  # a checklist: SPACE toggles, ENTER confirms the ticked rows
    chosen: set[int] = field(default_factory=set)
    _search: _Search = field(default_factory=_Search)

    def hint(self) -> str:
        if self.searchable and self._search.active:
            text = f"  Search: {self._search.query}▎  BACKSPACE edit  Ctrl+U clear  ESC stop"
        else:
            confirm = "SPACE toggle  ENTER confirm" if self.multi else "ENTER/SPACE select"
            text = f"  ↑↓ navigate  {confirm}  {'/ search  ' if self.searchable else ''}ESC cancel"
        return text + ("  ← previous" if self.back else "")

    def pick_many(self) -> frozenset[int] | Nav:
        """The checklist: the ticked rows on ENTER, `BACK` or `CANCEL`."""
        self.multi = True
        outcome = self.pick()
        return outcome if isinstance(outcome, Nav) else frozenset(self.chosen)

    def pick(self) -> int | Nav:
        if not sys.stdin.isatty():
            return CANCEL
        try:
            import curses
        except ImportError:
            return self._numbered()
        holder: list[int | Nav] = [CANCEL]
        try:
            curses.wrapper(lambda screen: holder.__setitem__(0, self._loop(screen)))
        except KeyboardInterrupt:
            return CANCEL
        except curses.error:
            return self._numbered()
        _drain()
        return holder[0]

    def _loop(self, screen: Any) -> int | Nav:
        _colors()
        cursor, offset = self.selected, 0
        while True:
            shown = matches(self.labels, self._search.query) if self.searchable else list(range(len(self.labels)))
            if shown and cursor not in shown:
                cursor = shown[0]
            start = self._draw(screen, shown, cursor, offset)
            height = max(1, screen.getmaxyx()[0] - start - 1)
            position = shown.index(cursor) if cursor in shown else 0
            offset = min(max(offset, position - height + 1), position)
            self._draw(screen, shown, cursor, offset)
            outcome = self._key(screen, screen.getch(), shown, position)
            if isinstance(outcome, tuple):
                cursor, offset = outcome[0], (0 if outcome[1] else offset)
                continue
            if outcome is not None:
                return outcome

    def _key(self, screen: Any, key: int, shown: list[int], position: int) -> int | Nav | tuple[int, bool] | None:
        """A resolution, or (new cursor, filter changed), or None to redraw."""
        import curses

        if key == _ESC:
            key = _escape(screen)
        search = self._search
        cursor = shown[position] if shown else self.selected
        moves = (curses.KEY_UP, curses.KEY_DOWN, curses.KEY_LEFT, curses.KEY_RIGHT, *_ENTER)
        if self.searchable and search.active and key not in moves:
            if key == _ESC:
                search.active, search.query = False, ""
            elif key in (curses.KEY_BACKSPACE, 127, 8):
                search.query = search.query[:-1]
            elif key == 21:  # Ctrl+U
                search.query = ""
            elif 32 <= key < 0x110000:
                search.query += chr(key)
            return (cursor, True)
        if self.searchable and key == ord("/"):
            search.active = True
            return (cursor, False)
        if key in (curses.KEY_UP, ord("k")) and shown:
            return (shown[(position - 1) % len(shown)], False)
        if key in (curses.KEY_DOWN, ord("j")) and shown:
            return (shown[(position + 1) % len(shown)], False)
        if self.multi and key == ord(" "):
            self.chosen.symmetric_difference_update({cursor})
            return (cursor, False)
        if key in (*_ENTER, ord(" ")):
            return cursor if shown else None
        if key == curses.KEY_LEFT and self.back:
            return BACK
        if key in (_ESC, 3, ord("q")):
            return CANCEL
        return None

    def _draw(self, screen: Any, shown: list[int], cursor: int, offset: int) -> int:
        import curses

        screen.clear()
        rows, cols = screen.getmaxyx()
        row = 0
        description = self.description.splitlines()
        for line in description[: max(0, rows - 4 - min(max(1, len(self.labels)), 5))]:
            _put(screen, row + 1, 0, line, cols, curses.A_NORMAL)
            row += 1
        title_attr = curses.A_BOLD | (curses.color_pair(2) if curses.has_colors() else 0)
        _put(screen, 0, 0, self.title, cols, title_attr)
        _put(screen, row + 1 if description else 1, 0, self.hint(), cols, curses.A_DIM)
        start = (row + 1 if description else 1) + 2
        if self.searchable and self._search.query and not shown:
            _put(screen, start, 0, "  No matches", cols, curses.A_DIM)
        for line, index in enumerate(shown[offset:]):
            y = start + line
            if y >= rows - 1:
                break
            here = index == cursor
            attr = curses.A_BOLD | (curses.color_pair(1) if curses.has_colors() else 0) if here else curses.A_NORMAL
            if self.multi:
                prefix = f" {'→' if here else ' '} [{'✓' if index in self.chosen else ' '}] "
            else:
                prefix = f" {'→' if here else ' '} ({'●' if index == self.selected else '○'}) "
            _put(screen, y, 0, prefix + self.labels[index], cols, attr)
        screen.refresh()
        return start

    def _numbered(self) -> int | Nav:
        print(self.title)
        for index, label in enumerate(self.labels):
            tick = ("[✓] " if index in self.chosen else "[ ] ") if self.multi else ""
            print(f"  {index + 1}. {tick}{label}")
        print()
        try:
            if self.multi:
                raw = input("Toggle numbers separated by commas, Enter to keep, q to cancel: ").strip()
                if not raw:
                    return self.selected
                tokens = raw.replace(",", " ").split()
                if not tokens or any(not v.isdecimal() or not 1 <= int(v) <= len(self.labels) for v in tokens):
                    return CANCEL
                self.chosen.symmetric_difference_update({int(v) - 1 for v in tokens})
                return self.selected
            raw = input(f"Choice [1-{len(self.labels)}] ({self.selected + 1}): ").strip()
        except EOFError, KeyboardInterrupt:
            print()
            return CANCEL
        if not raw:
            return self.selected
        return int(raw) - 1 if raw.isdigit() and 1 <= int(raw) <= len(self.labels) else CANCEL


def read_key(screen: Any) -> int:
    """`getch` for a picker that acts on raw curses key codes: a raw arrow sequence comes back as its arrow, a lone
    ESC as ESC, any other ESC sequence as -1 (ignored) (`main`'s `curses_ui.read_key`)."""
    key = screen.getch()
    return _escape(screen) if key == _ESC else key


def _escape(screen: Any) -> int:
    """After an ESC: the arrow key a raw `ESC [ X` / `ESC O X` sequence names (a terminal whose
    keypad mode curses did not decode), another key's -1 (ignored), or ESC itself when alone."""
    import curses

    screen.nodelay(True)
    try:
        tail = []
        while (code := screen.getch()) != -1 and len(tail) < 16:
            tail.append(code)
    finally:
        screen.nodelay(False)
    if not tail:
        return _ESC
    arrows = {ord("A"): curses.KEY_UP, ord("B"): curses.KEY_DOWN, ord("C"): curses.KEY_RIGHT, ord("D"): curses.KEY_LEFT}
    if len(tail) == 2 and tail[0] in (ord("["), ord("O")) and tail[1] in arrows:
        return arrows[tail[1]]
    return -1


def _put(screen: Any, y: int, x: int, text: str, cols: int, attr: int) -> None:
    import curses

    with contextlib.suppress(curses.error):
        screen.addnstr(y, x, text, max(0, cols - 1 - x), attr)


def _colors() -> None:
    import curses as c

    with contextlib.suppress(c.error):
        c.curs_set(0)
    if c.has_colors():
        c.start_color()
        c.use_default_colors()
        c.init_pair(1, c.COLOR_GREEN, -1)
        c.init_pair(2, c.COLOR_YELLOW, -1)


def _drain() -> None:
    """Drop keys typed while curses held the terminal, so the next prompt does not read them."""
    with contextlib.suppress(Exception):
        import termios

        termios.tcflush(sys.stdin.fileno(), termios.TCIFLUSH)
