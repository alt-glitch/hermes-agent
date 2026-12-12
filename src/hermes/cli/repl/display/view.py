"""How a conversation looks in the terminal: every line the chat prints, as pure functions of their
inputs and the skin. `write` is the one place printed output leaves; color is off when stdout is
not a terminal, under NO_COLOR or TERM=dumb. The live chrome under the conversation is `chrome`.

The glyph layout (default) frames each block (user message, answer) with a 40-cell accent rule
that never re-wraps on resize; `display.cli_layout: classic` boxes answers at the terminal's width.
"""

import os
import sqlite3
import sys
import time
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, TextIO

from hermes.cli.repl.display.markdown import width as cells
from hermes.cli.repl.display.skins import Skin, load

if TYPE_CHECKING:
    from hermes.cli.repl.conversation import Conversation
    from hermes.cli.repl.display.toolrows import Row
    from hermes.cli.repl.host import Disposition, Stats
    from hermes.core.home import Home
    from hermes.core.i18n import Strings
    from hermes.core.ids import SessionId
    from hermes.model import ToolCall
    from hermes.slash.reply import Reply
    from hermes.tools import ToolSurface

RESET, BOLD, DIM = "\x1b[0m", "\x1b[1m", "\x1b[2m"
RED = "\x1b[38;2;239;83;80m"
_RULE = 40  # a fixed rule never re-wraps when the terminal is resized
_PREVIEW_HEAD, _PREVIEW_TAIL = 2, 2
# The first-time hint about `/busy` (`onboarding.seen.busy_input_prompt`), per what Enter did.
_BUSY_TIPS = {
    "queue": "(tip) Your message was queued for the next turn. Use /busy interrupt to make Enter stop the current "
             "run instead, or /busy steer to inject mid-run. This tip only shows once.",
    "steer": "(tip) Your message was steered into the current run; it arrives after the next tool call. Use /busy "
             "interrupt or /busy queue to change this. This tip only shows once.",
    "redirect": "(tip) Your correction redirected the current run without discarding completed work. Use /stop to "
                "cancel or /busy queue to wait for a separate turn. This tip only shows once.",
    "interrupt": "(tip) Your message interrupted the current run. Use /busy queue to queue messages for the next "
                 "turn instead, or /busy steer to inject mid-run. This tip only shows once.",
}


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

    def glyph(self) -> str:
        return self.skin.brand("prompt_symbol", "\u276f").strip() or "\u276f"

    def rule(self) -> str:
        return self._fg("ui_accent", "─" * _RULE)

    @staticmethod
    def columns() -> int:
        import shutil

        return shutil.get_terminal_size().columns

    # -- the transcript ---------------------------------------------------------------------------

    def welcome(self, tip: str) -> str:
        """The two lines under the banner, and the blank row the composer sits below."""
        welcome = self.skin.brand("welcome", "Welcome to Hermes Agent! Type your message or /help for commands.")
        tip_line = self.strings("cli.tip_line", tip=tip)
        return (f"{self._fg('banner_text', welcome, '#FFF8DC')}\n"
                f"{self._style(DIM, self._fg('banner_dim', tip_line, '#B8860B'))}\n")

    def query_line(self, query: str) -> str:
        return f"{self._style(BOLD + chr(27) + '[34m', self.strings('cli.single_query.query_label'))} {query}"

    def user_echo(self, text: str) -> str:
        """The submitted message: a rule, the message (long ones as head, `... (+N more lines)`,
        tail), and a closing rule in the glyph layout; classic leads with `●` and no closing rule."""
        lines = text.split("\n")
        mark = "●" if self.classic else self.glyph()
        if len(lines) > _PREVIEW_HEAD + _PREVIEW_TAIL + 1:
            hidden = len(lines) - _PREVIEW_HEAD - _PREVIEW_TAIL
            key = "cli.stream.preview_more_lines_one" if hidden == 1 else "cli.stream.preview_more_lines_other"
            shown = [*(self._style(BOLD, line) for line in lines[:_PREVIEW_HEAD]),
                     self._style(DIM, self.strings(key, count=hidden)),
                     *(self._style(BOLD, line) for line in lines[-_PREVIEW_TAIL:])]
        else:
            shown = [self._style(BOLD, line) for line in lines]
        shown[0] = f"{self._fg('ui_accent', mark, bold=True)} {shown[0]}"
        body = "\n".join(shown)
        if self.classic:
            return f"\n{self.rule()}\n{body}\n{self.rule()}"
        return f"\n\n{self.rule()}\n{body}\n{self.rule()}"

    def slash_echo(self, line: str) -> str:
        return f"\n⚙️  {line}"

    def answer_open(self) -> str:
        glyph, name = self.brand()
        if self.classic:
            label = self.skin.brand("response_label", " ☤ Hermes ")
            fill = self.columns() - 2 - cells(label)
            return f"\n\n{self._fg('ui_accent', f'╭─{label}' + '─' * max(fill - 1, 0) + '╮')}"
        return f"\n{self.rule()}\n{self._fg('ui_accent', f'{glyph} {name}', bold=True)}"

    def answer_line(self, line: str) -> str:
        return self._fg("banner_text", line, "#FFF8DC") if line else line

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

    def tool_rows(self, found: Sequence[Row], seconds: float, neutral: bool = False) -> str:
        """`📖 Read calc.py  0.2s` / `✗ $ pytest -q  0.4s [exit 1]`: one line per row, the duration on
        the last; a failed row leads with a red `✗` (a neutral failure keeps its emoji, reason dim)."""
        out = []
        for index, row in enumerate(found):
            verb = row.verb.strip()
            mark = self._style(RED, "✗") if row.failure is not None and not neutral else (row.emoji or "●")
            line = f"{mark} {self._style(BOLD, verb[:1].upper() + verb[1:])}"
            if row.detail:
                line += f" {row.detail}"
            if index == len(found) - 1 and seconds >= 0.1:
                line += f"  {self._style(DIM, f'{seconds:.1f}s')}"
            if row.failure:
                line += self._style(DIM if neutral else RED, row.failure)
            out.append(line)
        return "\n".join(out)

    def turn_footer(self, summary: str) -> str:
        """`─ 12.4s · read 3 files · 7:02 AM` closing a turn."""
        now = datetime.now()
        clock = now.strftime("%-I:%M %p") if os.name != "nt" else now.strftime("%I:%M %p")
        return self._style(DIM, f"─ {summary} · {clock}" if summary else f"─ {clock}")

    def error_line(self, error: str) -> str:
        return self._fg("ui_error", error, "#ef5350")

    def error_lines(self, lead: str, hint: str) -> str:
        return f"{self._style(BOLD + chr(27) + '[31m', lead)}\n{self._style(DIM, hint)}"

    def interrupting(self, again: bool) -> str:
        return "\n" + self.strings("cli.tui.interrupting_again_hint" if again else "cli.tui.interrupting")

    def force_exiting(self) -> str:
        return "\n" + self.strings("cli.tui.force_exiting")

    def prompt_line(self, line: str) -> str:
        """What a closed question leaves in the scrollback (`main` prints it dim)."""
        return self._style(DIM, line)

    def interrupted_call(self) -> str:
        return "⚡ Interrupted during API call."

    def busy_disposition(self, disposition: Disposition, text: str) -> str:
        from hermes.cli.repl.host import Disposition as D

        preview = text[:80] + ("..." if len(text) > 80 else "")
        if disposition is D.REDIRECTED:
            return "  " + self._fg("ui_accent", self.strings("cli.tui.redirected_turn", preview=preview))
        if disposition is D.STEERED:
            return "  " + self._fg("ui_accent", self.strings("cli.tui.steered", preview=preview))
        if disposition is D.INTERRUPTED:
            return "\n" + self.strings("cli.chat.new_message_interrupting")
        return "  " + self.strings("cli.tui.queued_next_turn", preview=preview)

    def busy_tip(self, disposition: Disposition) -> str:
        """The one-time hint about `/busy`, the first time text is typed while a turn runs."""
        from hermes.cli.repl.host import Disposition as D

        key = {D.STEERED: "steer", D.QUEUED: "queue", D.REDIRECTED: "redirect", D.INTERRUPTED: "interrupt"}[disposition]
        return "  " + self._style(DIM, _BUSY_TIPS[key])

    def sending_after_interrupt(self, texts: Sequence[str]) -> str:
        combined = "\n".join(texts)
        preview = combined[:50] + ("..." if len(combined) > 50 else "")
        if len(texts) > 1:
            return "\n" + self.strings("cli.chat.sending_after_interrupt_multi", count=len(texts), preview=preview)
        return "\n" + self.strings("cli.chat.sending_after_interrupt", preview=preview)

    def reply(self, reply: Reply) -> str:
        from hermes.slash.reply import Tone

        def paint(text: str, tone: Tone) -> str:
            if tone is Tone.DIM:
                return self._style(DIM, text)
            if tone is Tone.BOLD:
                return self._style(BOLD, text)
            if tone is Tone.ACCENT:
                return self._fg("ui_accent", text, bold=True)
            if tone is Tone.ERROR:
                return self._style(BOLD + "\x1b[31m", text)
            if tone is Tone.WARN:
                return self._fg("ui_warn", text, "#ffa726")
            if tone is Tone.OK:
                return self._fg("ui_ok", text, "#4caf50")
            return text

        width = self.columns()
        out = []
        for line in reply.lines:
            breaks = _breaks("".join(span.text for span in line), width) if reply.word_wrap else set()
            at, parts = 0, []
            for span in line:
                text = "".join("\n" if at + i in breaks else ch for i, ch in enumerate(span.text))
                at += len(span.text)
                parts.append("\n".join(paint(piece, span.tone) for piece in text.split("\n")))
            out.append("".join(parts))
        return "\n".join(out)

    def goodbye(self) -> str:
        return f"\n{self.skin.brand('goodbye', 'Goodbye! ☤')}"

    def shutting_down(self) -> str:
        return self._style("\x1b[2;3m", self.strings("cli.tui.shutting_down"))

    def make_room(self) -> str:
        """Blank rows that scroll what the screen holds into the scrollback before the banner clears
        the screen (one row short: `write` ends the last)."""
        import shutil

        return "\n" * max(shutil.get_terminal_size().lines - 2, 0) if self.color else ""

    def clear_terminal(self) -> str:
        """Erase the scrollback and the screen, so the exit summary is all that stays (main's #38252)."""
        return "\x1b[3J\x1b[2J\x1b[H" if self.color else ""

    def resumed_line(self, label: str, session_id: str, title: str, counts: str) -> str:
        """Word-wrapped to the terminal, as main prints it through Rich; the id in bold."""
        title_part = f' "{title}"' if title else ""
        plain = f"{label} {session_id}{title_part} {counts}"
        breaks = _breaks(plain, self.columns())
        rows = "".join("\n" if i in breaks else ch for i, ch in enumerate(plain)).split("\n")
        return "\n".join(self._fg("ui_accent", row.replace(session_id, self._style(BOLD, session_id), 1))
                         for row in rows)

    @staticmethod
    def recap_entries(messages: Any, config: Mapping[str, Any]) -> tuple[list[tuple[str, str]], int]:
        """The resumed conversation as `(role, text)` rows for the recap panel (system and tool rows
        skipped, long texts cut per `display.resume_*`), and how many earlier rows were left out."""
        display = config.get("display")
        display = display if isinstance(display, Mapping) else {}
        user_cap = int(display.get("resume_max_user_chars", 300))
        answer_cap = int(display.get("resume_max_assistant_chars", 200))
        answer_lines = int(display.get("resume_max_assistant_lines", 3))
        entries: list[tuple[str, str]] = []
        last: tuple[int, str] | None = None
        for row in messages:
            role, content = row.get("role"), row.get("content")
            text = content if isinstance(content, str) else "".join(
                part.get("text", "") for part in content or [] if isinstance(part, Mapping))
            if role == "user":
                entries.append(("user", text[:user_cap] + "..." if len(text) > user_cap else text))
            elif role == "assistant" and text.strip():
                full = text.strip()
                lines = full.splitlines()
                shown = full if len(lines) <= answer_lines else "\n".join(lines[:answer_lines]) + " ..."
                entries.append(("assistant", shown[:answer_cap] + "..." if len(shown) > answer_cap else shown))
                last = (len(entries) - 1, full)
        if last is not None:
            entries[last[0]] = ("assistant", last[1])
        skipped = max(0, len(entries) - int(display.get("resume_exchanges", 10)) * 2)
        return entries[skipped:], skipped

    def recap(self, entries: Sequence[tuple[str, str]], skipped: int) -> str:
        """The `Previous Conversation` panel shown on resume: `● You:` / `◆ Hermes:` rows, dim, the last
        answer in full."""
        width = self.columns()
        inner = width - 4
        rows: list[tuple[str, str]] = []
        if skipped:
            rows.append(("dim", f"  {self.strings('cli.resume.earlier_messages', count=skipped)}"))
            rows.append(("", ""))
        you = f"  {self.strings('cli.resume.label_you')} "
        hermes = f"  {self.strings('cli.resume.label_assistant', agent_name='Hermes')} "
        for role, text in entries:
            label = you if role == "user" else hermes
            first, *rest = text.splitlines() or [""]
            rows += _wrapped(label + first, inner, " " * len(label))
            for more in rest:
                rows += _wrapped(" " * len(label) + more, inner, " " * len(label))
        rows.append(("", ""))
        title = f" {self.strings('cli.resume.panel_title')} "
        left = (width - 2 - cells(title)) // 2
        border = self.skin.color("session_border", "#8B8682")
        top = "╭" + "─" * left + title + "─" * (width - 2 - left - cells(title)) + "╮"
        body = [self._paint_border(border, "│") + " " + text + " " * max(0, inner - cells(text)) + " "
                + self._paint_border(border, "│") for _, text in rows]
        return "\n".join([self._paint_border(border, top), *body,
                          self._paint_border(border, "╰" + "─" * (width - 2) + "╯")])

    def _paint_border(self, hex_color: str, text: str) -> str:
        if not self.color:
            return text
        try:
            r, g, b = (int(hex_color.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4))
        except ValueError:
            return text
        return f"\x1b[2;38;2;{r};{g};{b}m{text}{RESET}"

    def banner(self, conversation: Conversation, *, model: str, session_id: str,
               surface: ToolSurface | None = None) -> str:
        """The startup banner; *surface* is a resumed conversation's pinned tools."""
        from hermes.cli.repl.display import banner

        facts = banner.gather(conversation.home, conversation.config, model=model, cwd=Path.cwd(),
                              session_id=session_id, surface=surface)
        text = banner.render(facts, width=self.columns(), color=self.color, skin=self.skin, classic=self.classic)
        return f"{text}\n" if text else text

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

    def forget_title(self, session_id: SessionId) -> None:
        """The stored title changed: the next repaint reads it again."""
        self._titles.pop(session_id, None)

    def session_title(self, home: Home, session_id: str, *, fresh: bool = False) -> str | None:
        """The stored title, re-read at most every 1.5 s (the chrome asks on every frame) unless
        *fresh* (the exit summary)."""
        cached = self._titles.get(session_id)
        now = time.monotonic()
        if cached and now - cached[0] < 1.5 and not fresh:
            return cached[1]
        title = None
        from hermes.store import StoreError
        from hermes.store.sessions import open_state_reader

        try:
            db = open_state_reader(home.path)
            if db is not None:
                try:
                    row = db.read(lambda conn: conn.execute("SELECT title FROM sessions WHERE id = ?",
                                                            (session_id,)).fetchone())
                finally:
                    db.close()
                title = row[0] if row else None
        except (OSError, sqlite3.Error, StoreError):
            title = None
        self._titles[session_id] = (now, title)
        return title

    # -- prompt_toolkit styles ------------------------------------------------------------------

    def prompt_style(self) -> dict[str, str]:
        c = self.skin.color
        return {
            "input-rule": c("session_border", "#8B8682"), "placeholder": f"{c('banner_dim', '#B8860B')} italic",
            "prompt": c("banner_text", "#FFF8DC"), "prompt-working": f"{c('banner_dim', '#B8860B')} italic",
            "status-bar": c("status_bar_text", "#C0C0C0"),
            "status-bar-strong": f"{c('status_bar_strong', '#FFD700')} bold",
            "status-bar-dim": c("status_bar_dim", "#8B8682"),
            "status-bar-good": f"{c('status_bar_good', '#8FBC8F')} bold",
            "status-bar-warn": f"{c('status_bar_warn', '#FFD700')} bold",
            "status-bar-bad": f"{c('status_bar_bad', '#FF8C00')} bold",
            "status-bar-critical": f"{c('status_bar_critical', '#FF6B6B')} bold",
            "status-bar-session-title": c("ui_label", "#DAA520"),
            "completion-menu": "bg:#1a1a2e #FFF8DC", "completion-menu.completion.current": "bg:#333355 #FFD700",
            "completion-menu.meta.completion": "bg:#1a1a2e #888888",
            "completion-menu.meta.completion.current": "bg:#333355 #FFBF00",
        }

    def prompt_fragments(self, *, busy: bool) -> list[tuple[str, str]]:
        if busy:
            glyph, _ = self.brand()
            return [("class:prompt-working", f"{glyph} {self.glyph()} ")]
        return [("class:prompt", f"{self.glyph()} ")]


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


def _wrapped(text: str, room: int, indent: str) -> list[tuple[str, str]]:
    """*text* word-wrapped to *room* cells, continuation rows behind *indent*."""
    rows: list[tuple[str, str]] = []
    body = text.lstrip(" ")
    line = text[:len(text) - len(body)]
    for word in body.split(" "):
        candidate = f"{line} {word}" if line.strip() else line + word
        if line.strip() and cells(candidate) > room:
            rows.append(("", line))
            line = indent + word
        else:
            line = candidate
    rows.append(("", line))
    return rows


def classic(config: Mapping[str, Any]) -> bool:
    """`display.cli_layout: classic` keeps the boxed transcript; anything else is the glyph layout."""
    display = config.get("display")
    layout = display.get("cli_layout") if isinstance(display, Mapping) else None
    return str(layout or "modern").strip().lower() == "classic"
