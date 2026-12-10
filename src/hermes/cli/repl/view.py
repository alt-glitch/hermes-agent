"""How a conversation looks in the terminal: every line the chat prints and every fragment of the
bottom chrome, as pure functions of their inputs and the skin. `write` is the one place printed
output leaves; color is off when stdout is not a terminal, under NO_COLOR or TERM=dumb."""

from __future__ import annotations

import os
import sys
import time
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, TextIO

from hermes.cli.repl.skins import Skin, load

if TYPE_CHECKING:
    from hermes.agent import Session
    from hermes.cli.i18n import Strings
    from hermes.cli.repl.conversation import Conversation
    from hermes.cli.repl.host import Disposition, Stats
    from hermes.cli.repl.settings import Settings
    from hermes.cli.slash.reply import Reply
    from hermes.core.home import Home
    from hermes.model import ToolCall
    from hermes.tools import Status

RESET, BOLD, DIM = "\x1b[0m", "\x1b[1m", "\x1b[2m"
_RULE = 40  # a fixed rule never re-wraps when the terminal is resized
Fragments = list[tuple[str, str]]


class View:
    def __init__(self, strings: Strings, *, color: bool, skin: Skin | None = None, out: TextIO | None = None) -> None:
        self.strings = strings
        self.color = color
        self.skin = skin or load("default")
        self._out = out
        self._titles: dict[str, tuple[float, str | None]] = {}

    @classmethod
    def for_terminal(cls, config: Mapping[str, Any], strings: Strings, environ: Mapping[str, str],
                     home: Path | None = None) -> View:
        color = sys.stdout.isatty() and "NO_COLOR" not in environ and environ.get("TERM") != "dumb"
        display = config.get("display")
        name = display.get("skin") if isinstance(display, Mapping) else None
        return cls(strings, color=color, skin=load(str(name or "default"), home))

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
        return f"{code}{text}{RESET}" if self.color else text

    def brand(self) -> tuple[str, str]:
        parts = self.skin.brand("response_label", " ☤ Hermes ").split(None, 1)
        return (parts[0], parts[1].strip()) if len(parts) == 2 else ("☤", "Hermes")

    def glyph(self) -> str:
        return self.skin.brand("prompt_symbol", "\u276f").strip() or "\u276f"

    def rule(self) -> str:
        return self._fg("ui_accent", "─" * _RULE)

    # -- the transcript ---------------------------------------------------------------------------

    def query_line(self, query: str) -> str:
        return f"{self._style(BOLD + chr(27) + '[34m', self.strings('cli.single_query.query_label'))} {query}"

    def user_echo(self, text: str) -> str:
        first, *rest = text.split("\n")
        body = "\n".join([f"{self._fg('ui_accent', self.glyph(), bold=True)} {self._style(BOLD, first)}",
                          *(f"  {line}" for line in rest)])
        return f"\n{self.rule()}\n{body}\n{self.rule()}"

    def answer_open(self) -> str:
        glyph, name = self.brand()
        return f"\n{self.rule()}\n{self._fg('ui_accent', f'{glyph} {name}', bold=True)}"

    def answer_line(self, line: str) -> str:
        return line

    def answer(self, text: str) -> str:
        return f"{self.answer_open()}\n{text}\n{self.rule()}"

    def tool_progress(self, call: ToolCall) -> str | None:
        from hermes.cli.repl.toolrows import progress_line

        return progress_line(call)

    def tool_row(self, call: ToolCall, status: Status, content: str, mode: str) -> str | None:
        if mode == "off":
            return None
        from hermes.cli.repl.toolrows import progress_line

        return progress_line(call)

    def turn_footer(self, seconds: float, tools: int) -> str:
        clock = datetime.now().strftime("%-I:%M %p" if os.name != "nt" else "%I:%M %p")
        parts = [_duration(seconds)]
        if tools:
            parts.append(f"ran {tools} command" + ("s" if tools != 1 else ""))
        return "\n" + self._style(DIM, f"─ {' · '.join(parts)} · {clock}")

    def error_line(self, error: str) -> str:
        return self._fg("ui_error", error, "#ef5350")

    def error_lines(self, lead: str, hint: str) -> str:
        return f"{self._style(BOLD + chr(27) + '[31m', lead)}\n{self._style(DIM, hint)}"

    def interrupting(self, text: str) -> str:
        return text

    def busy_disposition(self, disposition: Disposition, text: str, *, first_tip: bool) -> str:
        from hermes.cli.repl.host import Disposition as D

        preview = " ".join(text.split())
        preview = preview if len(preview) <= 80 else preview[:77] + "..."
        if disposition is D.STEERED:
            return "  " + self.strings("cli.tui.steered", preview=preview)
        line = "  " + self.strings("cli.tui.queued_next_turn", preview=preview)
        if disposition is D.INTERRUPTED:
            line = "  " + self.strings("cli.tui.interrupting")
        return line

    def reply(self, reply: Reply) -> str:
        from hermes.cli.slash.reply import Tone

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

        return "\n".join("".join(paint(span.text, span.tone) for span in line) for line in reply.lines)

    def new_session_line(self, session_id: str, title: str) -> str:
        return self._style(DIM, f"  New session started: {session_id}" + (f" ({title})" if title else ""))

    def goodbye(self) -> str:
        return f"\n{self.skin.brand('goodbye', 'Goodbye! ☤')}"

    def resumed_line(self, label: str, session_id: str, title: str, counts: str) -> str:
        return (f"{self._fg('ui_accent', label, bold=True)} {self._style(BOLD, session_id)}"
                f"{self._fg('ui_accent', title, bold=True) if title else ''} {counts}")

    def banner(self, conversation: Conversation, session: Session) -> str:
        import shutil

        from hermes.cli.repl import banner

        facts = banner.gather(conversation.home, conversation.config, model=session.route.model,
                              cwd=Path.cwd(), session_id=session.id)
        return banner.render(facts, width=shutil.get_terminal_size().columns, color=self.color, skin=self.skin,
                             classic=_classic(conversation.config))

    def welcome(self, settings: Settings) -> str:
        from hermes.cli.repl.tips import random_tip

        welcome = self.skin.brand("welcome", "Welcome to Hermes Agent! Type your message or /help for commands.")
        tip = self.strings("cli.help.tip_line", tip=random_tip(self.strings))
        return f"\n{welcome}\n{self._style(DIM, tip)}"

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

    def session_title(self, home: Home, session_id: str) -> str | None:
        """The stored title, re-read at most every 2 s (the chrome asks on every frame)."""
        cached = self._titles.get(session_id)
        now = time.monotonic()
        if cached and now - cached[0] < 2.0:
            return cached[1]
        title = None
        try:
            from hermes.store.sessions import open_state_reader

            db = open_state_reader(home.path)
            if db is not None:
                try:
                    row = db.read(lambda conn: conn.execute("SELECT title FROM sessions WHERE id = ?",
                                                            (session_id,)).fetchone())
                finally:
                    db.close()
                title = row[0] if row else None
        except Exception:
            title = None
        self._titles[session_id] = (now, title)
        return title

    # -- the bottom chrome (prompt_toolkit fragments) ---------------------------------------------

    def prompt_style(self) -> dict[str, str]:
        rule = self.skin.color("input_rule", "#CD7F32")
        bar_bg, bar_text = self.skin.color("status_bar_bg", "#1a1a2e"), self.skin.color("status_bar_text", "#C0C0C0")
        return {"input-rule": rule, "placeholder": "#888888 italic", "status-bar": f"bg:{bar_bg} {bar_text}",
                "status-bar-strong": f"bg:{bar_bg} {self.skin.color('status_bar_strong', '#FFD700')} bold",
                "status-bar-dim": f"bg:{bar_bg} {self.skin.color('status_bar_dim', '#8B8682')}",
                "prompt": "", "spinner": "#888888"}

    def prompt_fragments(self, *, busy: bool) -> Fragments:
        if busy:
            glyph, _ = self.brand()
            return [("class:prompt", f"{glyph} {self.glyph()} ")]
        return [("class:prompt", f"{self.glyph()} ")]

    def input_rule(self, width: int, title: str | None) -> Fragments:
        if not title:
            return [("class:input-rule", "─" * width)]
        label = f" {title} ─"
        return [("class:input-rule", "─" * max(width - len(label), 0) + label)]

    def spinner_fragments(self, elapsed: float) -> Fragments:
        frames = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
        frame = frames[int(elapsed * 10) % len(frames)]
        return [("class:spinner", f"{frame} {self.strings('cli.modern.working')} {_duration(elapsed)}")]

    def status_fragments(self, width: int, *, model: str, busy: bool, prompt_tokens: int, elapsed: float,
                         turn: float, cwd: str) -> Fragments:
        glyph, _ = self.brand()
        ctx = f"{prompt_tokens}" if prompt_tokens else "ctx --"
        left = f" {glyph} {model} · {ctx} · [{'░' * 10}] -- · {_duration(elapsed)}"
        if busy:
            left += f" · ⏱ {_duration(turn)}"
        hints = "enter queue · ctrl+c stop" if busy else "/ commands · @ files · ! shell"
        home = os.path.expanduser("~")
        short = "~" + cwd[len(home):] if cwd == home or cwd.startswith(home + os.sep) else cwd
        room = width - len(left) - len(hints) - 4
        place = short if len(short) <= room else "…" + short[-max(room - 1, 0):] if room > 1 else ""
        body = f"{left} · {place}" if place else left
        pad = max(width - len(body) - len(hints) - 1, 1)
        return [("class:status-bar", body + " " * pad + hints + " ")]


def _classic(config: Mapping[str, Any]) -> bool:
    """`display.cli_layout: classic` keeps the boxed transcript; anything else is the glyph layout."""
    display = config.get("display")
    layout = display.get("cli_layout") if isinstance(display, Mapping) else None
    return str(layout or "modern").strip().lower() == "classic"


def _duration(seconds: float) -> str:
    seconds = max(seconds, 0.0)
    if seconds < 60:
        return f"{seconds:.0f}s" if seconds >= 10 else f"{seconds:.1f}s"
    minutes, rest = divmod(int(seconds), 60)
    return f"{minutes}m {rest}s"
