"""How a one-query chat looks in the terminal (`chat -q`): every line it prints, as pure functions of their inputs
and the skin. `write` is the one place printed output leaves; color is off when stdout is not a terminal, under
NO_COLOR or TERM=dumb.

The glyph layout (default) frames the answer with a 40-cell accent rule that never re-wraps on resize;
`display.cli_layout: classic` boxes it at the terminal's width.
"""

import sqlite3
import sys
import time
import unicodedata
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, TextIO

from hermes.core.skins import Skin, load

if TYPE_CHECKING:
    from hermes.cli.repl.host import Stats
    from hermes.core.home import Home
    from hermes.core.i18n import Strings
    from hermes.model import ToolCall

RESET, BOLD, DIM = "\x1b[0m", "\x1b[1m", "\x1b[2m"
_RULE = 40  # a fixed rule never re-wraps when the terminal is resized


class View:
    def __init__(self, strings: Strings, *, color: bool, skin: Skin | None = None, out: TextIO | None = None,
                 classic: bool = False) -> None:
        self.strings = strings
        self.color = color
        self.skin = skin or load("default")
        self.classic = classic
        self._out = out
        self._titles: dict[str, tuple[float, str | None]] = {}

    @classmethod
    def for_terminal(cls, config: Mapping[str, Any], strings: Strings, environ: Mapping[str, str],
                     home: Path | None = None) -> View:
        color = sys.stdout.isatty() and "NO_COLOR" not in environ and environ.get("TERM") != "dumb"
        display = config.get("display")
        name = display.get("skin") if isinstance(display, Mapping) else None
        return cls(strings, color=color, skin=load(str(name or "default"), home), classic=classic(config))

    def write(self, text: str) -> None:
        out = self._out or sys.stdout
        out.write(text + "\n")
        out.flush()

    # -- styling ----------------------------------------------------------------------------------

    def _fg(self, key: str, text: str, fallback: str = "#FFBF00", *, bold: bool = False) -> str:
        if not self.color:
            return text
        hex_color = self.skin.color(key, fallback).lstrip("#")
        try:
            r, g, b = (int(hex_color[i:i + 2], 16) for i in (0, 2, 4))
        except ValueError:
            return f"{BOLD}{text}{RESET}" if bold else text
        return f"\x1b[{'1;' if bold else ''}38;2;{r};{g};{b}m{text}{RESET}"

    def _style(self, code: str, text: str) -> str:
        return f"{code}{text}{RESET}" if self.color and text else text

    def brand(self) -> tuple[str, str]:
        parts = self.skin.brand("response_label", " ☤ Hermes ").split(None, 1)
        return (parts[0], parts[1].strip()) if len(parts) == 2 else ("☤", "Hermes")

    def rule(self) -> str:
        return self._fg("ui_accent", "─" * _RULE)

    @staticmethod
    def columns() -> int:
        import shutil

        return shutil.get_terminal_size().columns

    # -- the transcript ---------------------------------------------------------------------------

    def query_line(self, query: str) -> str:
        return f"{self._style(BOLD + chr(27) + '[34m', self.strings('cli.single_query.query_label'))} {query}"

    def answer_open(self) -> str:
        glyph, name = self.brand()
        if self.classic:
            label = self.skin.brand("response_label", " ☤ Hermes ")
            fill = self.columns() - 2 - cells(label)
            return f"\n\n{self._fg('ui_accent', f'╭─{label}' + '─' * max(fill - 1, 0) + '╮')}"
        return f"\n{self.rule()}\n{self._fg('ui_accent', f'{glyph} {name}', bold=True)}"

    def answer_close(self) -> str:
        if self.classic:
            return self._fg("ui_accent", "╰" + "─" * (self.columns() - 2) + "╯")
        return self.rule()

    def answer(self, text: str) -> str:
        return f"{self.answer_open()}\n{text}\n{self.answer_close()}"

    def tool_progress(self, call: ToolCall) -> str | None:
        from hermes.cli.repl.display.toolrows import rows

        found = rows(call.name, call.arguments, "", False, self.strings, emojis=self.skin.tool_emojis)
        return f"{found[0].emoji} {found[0].verb} {found[0].detail}".rstrip()

    def error_line(self, error: str) -> str:
        return self._fg("ui_error", error, "#ef5350")

    def error_lines(self, lead: str, hint: str) -> str:
        return f"{self._style(BOLD + chr(27) + '[31m', lead)}\n{self._style(DIM, hint)}"

    def goodbye(self) -> str:
        return f"\n{self.skin.brand('goodbye', 'Goodbye! ☤')}"

    def resumed_line(self, label: str, session_id: str, title: str, counts: str) -> str:
        """Word-wrapped to the terminal, as main prints it through Rich; the id in bold."""
        title_part = f' "{title}"' if title else ""
        plain = f"{label} {session_id}{title_part} {counts}"
        breaks = _breaks(plain, self.columns())
        rows = "".join("\n" if i in breaks else ch for i, ch in enumerate(plain)).split("\n")
        return "\n".join(self._fg("ui_accent", row.replace(session_id, self._style(BOLD, session_id), 1))
                         for row in rows)

    def exit_summary(self, session_id: str, stats: Stats, elapsed: float, profile_flag: str,
                     title: str | None = None) -> str:
        if not stats.messages:
            return self.goodbye()
        t = self.strings
        hours, rest = divmod(int(elapsed), 3600)
        minutes, seconds = divmod(rest, 60)
        duration = t("cli.shared.duration_s", seconds=seconds)
        if hours:
            duration = t("cli.shared.duration_hm_rest", hours=hours, minutes=minutes, rest=duration)
        elif minutes:
            duration = t("cli.shared.duration_m_rest", minutes=minutes, rest=duration)
        lines = ["", t("cli.session.exit_resume_hint"), f"  hermes --resume {session_id}{profile_flag}"]
        if title:
            lines.append(f'  hermes -c "{title}"{profile_flag}')
        lines += ["", t("cli.session.exit_label_session", session_id=session_id)]
        if title:
            lines.append(t("cli.session.exit_label_title", title=title))
        lines.append(t("cli.session.exit_label_duration", duration=duration))
        lines.append(t("cli.session.exit_label_messages", count=stats.messages, user=stats.user,
                       tool_calls=stats.tool_calls))
        return "\n".join(lines)

    def session_title(self, home: Home, session_id: str, *, fresh: bool = False) -> str | None:
        """The stored title, re-read at most every 1.5 s (the chrome asks on every frame) unless
        *fresh* (the exit summary)."""
        cached = self._titles.get(session_id)
        now = time.monotonic()
        if cached and now - cached[0] < 1.5 and not fresh:
            return cached[1]
        title = None
        from hermes.store import StoreError
        from hermes.store.sessions import inspect_history

        try:
            with inspect_history(home.path) as reader:
                if reader is not None:
                    row = reader.db.read(lambda conn: conn.execute(
                        "SELECT title FROM sessions WHERE id = ?", (session_id,)).fetchone())
                    title = row[0] if row else None
        except (OSError, sqlite3.Error, StoreError):
            title = None
        self._titles[session_id] = (now, title)
        return title

    # -- prompt_toolkit styles ------------------------------------------------------------------

def cells(text: str) -> int:
    """Terminal cells *text* takes: wide East Asian characters two, combining marks and joiners none."""
    return sum(0 if unicodedata.combining(ch) or ch in "\u200b\u200d\ufe0f" else
               2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in text)


def _breaks(text: str, width: int) -> set[int]:
    """Positions of the spaces where *text* breaks to fit *width* cells, word by word (a word wider
    than a row is left to the terminal)."""
    breaks: set[int] = set()
    start, last_space = 0, -1
    for i, ch in enumerate(text):
        if ch == " ":
            last_space = i
        if cells(text[start:i + 1]) > width and last_space > start:
            breaks.add(last_space)
            start, last_space = last_space + 1, -1
    return breaks


def classic(config: Mapping[str, Any]) -> bool:
    """`display.cli_layout: classic` keeps the boxed transcript; anything else is the glyph layout."""
    display = config.get("display")
    layout = display.get("cli_layout") if isinstance(display, Mapping) else None
    return str(layout or "modern").strip().lower() == "classic"
