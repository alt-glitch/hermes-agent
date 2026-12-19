"""`hermes sessions browse`: pick a conversation from the list and resume it.

The rows are `hermes sessions list`'s (the one session query), up to `--limit`, each with how its last turn
ended and its message count. On a terminal it is `main`'s full-screen picker (hermes_cli/sessions_cmd_browse.py):
↑↓ move, typing filters by title, preview, id or source (Backspace edits, Esc clears, a second Esc leaves), Enter
resumes, `d` asks y/N and deletes the row as `hermes sessions delete` does, `q` leaves. Away from a terminal, on
Windows (no curses) or when curses cannot drive the terminal, it is `main`'s numbered list: the rows, then a prompt
that reads a number from stdin (end of input or `q` cancels).
"""

import contextlib
import sqlite3
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from hermes.cli import entry
from hermes.cli.argv import scan
from hermes.cli.commands.sessions import listing_scope, remove, with_reader
from hermes.cli.context import Context
from hermes.cli.table.sessions import SessionsBrowse
from hermes.core.profiles.ownership import ProfileOwner
from hermes.services.setup.menu import read_key
from hermes.slash import relative_time
from hermes.store.sessions import DeleteRefused, LastTurn, ListedSession, SessionReader, SessionStore, open_state

if sys.platform != "win32":   # Windows has no curses: the numbered list, as `main` falls back
    import curses

TAGS = {LastTurn.COMPLETE: "done", LastTurn.INTERRUPTED: "intr", LastTurn.ERROR: "err", LastTurn.EMPTY: "empty"}
# main's colour pair of each tag: 1 green, 2 yellow, 4 dim, 5 red
TAG_PAIRS = {LastTurn.COMPLETE: 1, LastTurn.INTERRUPTED: 2, LastTurn.ERROR: 5, LastTurn.EMPTY: 4}
# [arrow 3] [title/preview flexible] [status 5] [msgs 5] [active 12] [src 6] [id 18], as main lays them out
FIXED_COLS = 3 + 5 + 2 + 5 + 2 + 12 + 6 + 18 + 6

Delete = Callable[[ListedSession], str | None]   # a row -> None once deleted, else why not (the footer says it)


def main(ctx: Context[SessionsBrowse]) -> int:
    admit = listing_scope(ctx.args.source, ctx.args.all)
    limit = ctx.args.limit or 500

    def load(reader: SessionReader) -> tuple[list[ListedSession], dict[str, LastTurn]]:
        rows = reader.list_conversations(admit, limit)
        return rows, reader.last_turns([row.id for row in rows])

    found = with_reader(ctx, "browse", load)
    if isinstance(found, int):
        return found
    rows, turns = found
    if not rows:
        print("No sessions found.")
        return 0
    chosen = browse(rows, turns, deleter(ctx)) if _screen() else pick(rows, turns, time.time())
    if chosen is None:
        print("Cancelled.")
        return 0
    print(f"Resuming session: {chosen}")
    return resume(ctx, chosen)


def _screen() -> bool:
    return sys.platform != "win32" and sys.stdin.isatty() and sys.stdout.isatty()


def deleter(ctx: Context[SessionsBrowse]) -> Delete:
    """`hermes sessions delete <id> --yes` for one row, its outcome in the footer's words."""
    profile = ProfileOwner.bind(ctx.home.path)

    def delete(row: ListedSession) -> str | None:
        if reason := profile.problem():
            return reason
        try:
            db = open_state(ctx.home.path)
        except sqlite3.Error:
            return "Delete failed."
        try:
            store = SessionStore(db)
            sid = store.resolve_id(row.id)
            return None if sid and remove(ctx, profile, store, sid, store.deletion_scope(sid)) else "Delete failed."
        except DeleteRefused as refused:
            return str(refused)
        finally:
            db.close()

    return delete


def browse(rows: list[ListedSession], turns: dict[str, LastTurn], delete: Delete) -> str | None:
    """The full-screen picker; the chosen id, or None when left. The numbered list when curses cannot start."""
    picker = Picker(rows, turns, delete)
    try:
        curses.wrapper(picker.run)
    except curses.error:
        return pick(rows, turns, time.time())
    except KeyboardInterrupt:
        return None
    return picker.result


@dataclass
class Picker:
    """main's `_CursesBrowser`: its state and one frame per key."""

    rows: list[ListedSession]
    turns: dict[str, LastTurn]
    delete: Delete
    result: str | None = None
    cursor: int = 0
    scroll: int = 0
    search: str = ""
    confirm: ListedSession | None = None   # the row a `d` asks about
    flash: str = ""                        # said once in the footer
    shown: list[ListedSession] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.shown = list(self.rows)

    def run(self, screen: Any) -> None:
        _colors()
        while True:
            screen.clear()
            height, width = screen.getmaxyx()
            if height < 5 or width < 40:
                _put(screen, 0, 0, "Terminal too small", width, curses.A_NORMAL)
                screen.refresh()
                screen.getch()
                return
            self.draw(screen, height, width, time.time())
            screen.refresh()
            if self.key(read_key(screen)):
                return

    def draw(self, screen: Any, height: int, width: int, now: float) -> None:
        if self.search:
            header, attr = f"  Browse sessions — filter: {self.search}█", curses.A_BOLD | _pair(3)
        else:
            header = "  Browse sessions — ↑↓ navigate  Enter select  Type to filter  Esc quit"
            attr = curses.A_BOLD | _pair(2)
        _put(screen, 0, 0, header, width - 1, attr)
        name_width = max(20, width - FIXED_COLS)
        columns = f"   {'Title / Preview':<{name_width}}  {'Stat':<5}  {'Msgs':>5}  {'Active':<10}  {'Src':<5} {'ID'}"
        _put(screen, 1, 0, columns, width - 1, _pair(4, curses.A_DIM))
        visible = max(height - 4, 1)   # header, column header, blank, footer
        if not self.shown:
            _put(screen, 3, 0, "  No sessions match the filter.", width - 1, curses.A_DIM)
        else:
            self.cursor = max(min(self.cursor, len(self.shown) - 1), 0)
            if self.cursor < self.scroll:
                self.scroll = self.cursor
            elif self.cursor >= self.scroll + visible:
                self.scroll = self.cursor - visible + 1
            tag_x = 3 + max(20, (width - 3) - FIXED_COLS) + 2
            for line, index in enumerate(range(self.scroll, min(len(self.shown), self.scroll + visible))):
                y = line + 3
                if y >= height - 1:
                    break
                row, selected = self.shown[index], index == self.cursor
                text = (" → " if selected else "   ") + row_text(row, self.turns.get(row.id), width - 3, now)
                _put(screen, y, 0, text, width - 1, curses.A_BOLD | _pair(1) if selected else curses.A_NORMAL)
                if not selected and tag_x + 5 < width - 1:   # the status tag in its own colour
                    turn = self.turns.get(row.id)
                    tag = f"{TAGS[turn] if turn is not None else '-':<5}"
                    _put(screen, y, tag_x, tag, 5, _pair(TAG_PAIRS[turn]) if turn is not None else curses.A_NORMAL)
        text, attr = self.footer()
        _put(screen, height - 1, 0, text, width - 1, attr)

    def footer(self) -> tuple[str, int]:
        if self.confirm is not None:
            return f"  Delete session '{_clip(_label(self.confirm), 40)}'? [y/N]", curses.A_BOLD | _pair(5)
        if self.flash:
            said, self.flash = self.flash, ""
            return f"  {said}", _pair(4, curses.A_DIM)
        text = f"  {self.cursor + 1 if self.shown else 0}/{len(self.shown) or len(self.rows)} sessions"
        if self.shown and len(self.shown) < len(self.rows):
            text += f" (filtered from {len(self.rows)})"
        if not self.search:
            text += "   d delete"
        return text, _pair(4, curses.A_DIM)

    def key(self, key: int) -> bool:
        """Apply one key; True when the picker should close."""
        if self.confirm is not None:   # only an explicit y deletes
            target, self.confirm = self.confirm, None
            if key not in (ord("y"), ord("Y")):
                return False
            if (refused := self.delete(target)) is not None:
                self.flash = refused
                return False
            self.flash = "Deleted."
            self.rows[:] = [row for row in self.rows if row.id != target.id]
            self.refilter(reset=False)
            return not self.rows
        if key in (curses.KEY_UP, curses.KEY_DOWN):
            if self.shown:
                self.cursor = (self.cursor + (1 if key == curses.KEY_DOWN else -1)) % len(self.shown)
        elif key in (curses.KEY_ENTER, 10, 13):
            if self.shown:
                self.result = self.shown[self.cursor].id
            return True
        elif key == 27:   # the first Esc clears the filter, the next leaves
            if not self.search:
                return True
            self.search = ""
            self.refilter()
        elif key in (curses.KEY_BACKSPACE, 127, 8):
            if self.search:
                self.search = self.search[:-1]
                self.refilter()
        elif key == ord("q") and not self.search:
            return True
        elif key == ord("d") and not self.search and self.shown:   # mid-search, d is typed into the filter
            self.confirm = self.shown[self.cursor]
        elif 32 <= key <= 126:
            self.search += chr(key)
            self.refilter()
        return False

    def refilter(self, *, reset: bool = True) -> None:
        query = self.search.lower()
        self.shown = [row for row in self.rows if _matches(row, query)] if query else list(self.rows)
        if reset:
            self.cursor = self.scroll = 0


def row_text(row: ListedSession, turn: LastTurn | None, width: int, now: float) -> str:
    """main's `_format_row`: the label in what the fixed columns leave, then status, messages, activity, source and
    the id's first 18 characters."""
    name_width = max(20, width - FIXED_COLS)
    short = row.id[:18]
    name = ((row.title or "").strip() or row.preview.strip())[:name_width] or short
    tag = TAGS[turn] if turn is not None else "-"
    return (f"{name:<{name_width}}  {tag:<5}  {row.message_count:>5}  {relative_time(row.last_active, now):<10}  "
            f"{row.source[:6]:<5} {short}")


def _matches(row: ListedSession, query: str) -> bool:
    """Case-blind substring of the title, preview, id or source."""
    return any(query in (text or "").lower() for text in (row.title, row.preview, row.id, row.source))


def _label(row: ListedSession) -> str:
    return (row.title or "").strip() or row.preview.strip() or row.id


def _clip(text: str, n: int) -> str:
    return text if len(text) <= n else text[: n - 3] + "..."


def _pair(n: int, fallback: int = 0) -> int:
    return curses.color_pair(n) if curses.has_colors() else fallback


def _colors() -> None:
    """main's palette: 1 selected, 2 header, 3 search, 4 dim, 5 delete or error."""
    with contextlib.suppress(curses.error):
        curses.curs_set(0)
    if curses.has_colors():
        curses.start_color()
        curses.use_default_colors()
        dim = 8 if curses.COLORS > 8 else curses.COLOR_WHITE
        for n, colour in enumerate((curses.COLOR_GREEN, curses.COLOR_YELLOW, curses.COLOR_CYAN, dim,
                                    curses.COLOR_RED), 1):
            curses.init_pair(n, colour, -1)


def _put(screen: Any, y: int, x: int, text: str, width: int, attr: int) -> None:
    with contextlib.suppress(curses.error):
        screen.addnstr(y, x, text, width, attr)


def row_line(n: int, row: ListedSession, turn: LastTurn | None, now: float) -> str:
    label = (row.title or "").strip() or row.preview.strip() or row.id
    label = label if len(label) <= 50 else label[:47] + "..."
    tag = TAGS[turn] if turn is not None else "-"
    return (f"  {n:>3}. {label:<50}  {tag:<5}  {row.message_count:>5}  {relative_time(row.last_active, now):<10}"
            f"  {row.source[:6]}")


def pick(rows: list[ListedSession], turns: dict[str, LastTurn], now: float) -> str | None:
    """The numbered list and its prompt; the chosen id, or None when cancelled."""
    print("\n  Browse sessions  (enter number to resume, q to cancel)\n")
    for n, row in enumerate(rows, start=1):
        print(row_line(n, row, turns.get(row.id), now))
    while True:
        try:
            answer = input(f"\n  Select [1-{len(rows)}]: ").strip()
        except (KeyboardInterrupt, EOFError):
            print()
            return None
        if not answer or answer.lower() in {"q", "quit", "exit"}:
            return None
        try:
            index = int(answer)
        except ValueError:
            print("  Invalid input. Enter a number or q to cancel.")
            continue
        if 1 <= index <= len(rows):
            return rows[index - 1].id
        print(f"  Invalid selection. Enter 1-{len(rows)} or q to cancel.")


def resume(ctx: Context[SessionsBrowse], session_id: str) -> int:
    """`hermes --resume <id>` in this process, in the same profile (`main` re-executes itself the same way)."""
    profile = ("-p", ctx.invocation.profile) if ctx.invocation.profile else ()
    return entry.run(scan([*profile, "--resume", session_id]), ctx.environ)
