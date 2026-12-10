"""How a conversation looks in the terminal: every line the chat prints, as text with the skin's
colors (none when color is off). Pure functions of their inputs and the view's settings; `write`
is the one place output leaves."""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, TextIO

if TYPE_CHECKING:
    from hermes.cli.i18n import Strings
    from hermes.cli.repl.host import Stats
    from hermes.model import ToolCall

RESET, BOLD, DIM = "\x1b[0m", "\x1b[1m", "\x1b[2m"
_RULE_WIDTH = 40  # a fixed rule never re-wraps when the terminal is resized


@dataclass(frozen=True, slots=True)
class Palette:
    accent: str = "#FFBF00"
    error: str = "#ef5350"
    label: str = "#DAA520"


class View:
    def __init__(self, strings: Strings, *, color: bool, palette: Palette | None = None,
                 out: TextIO | None = None, brand: tuple[str, str] = ("☤", "Hermes"),
                 goodbye: str = "Goodbye! ☤") -> None:
        self.strings = strings
        self.color = color
        self.palette = palette or Palette()
        self.brand = brand
        self.goodbye_text = goodbye
        self._out = out

    @classmethod
    def for_terminal(cls, config: Mapping[str, Any], strings: Strings, environ: Mapping[str, str]) -> View:
        color = sys.stdout.isatty() and "NO_COLOR" not in environ and environ.get("TERM") != "dumb"
        return cls(strings, color=color)

    def write(self, text: str) -> None:
        out = self._out or sys.stdout
        out.write(text + "\n")
        out.flush()

    def _fg(self, hex_color: str, text: str, *, bold: bool = False) -> str:
        if not self.color:
            return text
        r, g, b = (int(hex_color.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4))
        return f"\x1b[{'1;' if bold else ''}38;2;{r};{g};{b}m{text}{RESET}"

    def _style(self, code: str, text: str) -> str:
        return f"{code}{text}{RESET}" if self.color else text

    def rule(self) -> str:
        return self._fg(self.palette.accent, "─" * _RULE_WIDTH)

    def query_line(self, query: str) -> str:
        label = self.strings("cli.single_query.query_label")
        return f"{self._style(BOLD + '\x1b[34m', label)} {query}"

    def tool_progress(self, call: ToolCall) -> str | None:
        from hermes.cli.repl.toolrows import progress_line

        return progress_line(call)

    def answer(self, text: str) -> str:
        glyph, name = self.brand
        head = self._fg(self.palette.accent, f"{glyph} {name}", bold=True)
        return f"\n{self.rule()}\n{head}\n{text}\n{self.rule()}"

    def error_line(self, error: str) -> str:
        return self._fg(self.palette.error, error)

    def error_lines(self, lead: str, hint: str) -> str:
        return f"{self._style(BOLD + '\x1b[31m', lead)}\n{self._style(DIM, hint)}"

    def goodbye(self) -> str:
        return f"\n{self.goodbye_text}"

    def resumed_line(self, label: str, session_id: str, title: str, counts: str) -> str:
        return (f"{self._fg(self.palette.accent, label, bold=True)} {self._style(BOLD, session_id)}"
                f"{self._fg(self.palette.accent, title, bold=True) if title else ''} {counts}")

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


def terminal_width(default: int = 80) -> int:
    try:
        return os.get_terminal_size().columns
    except OSError:
        return default
