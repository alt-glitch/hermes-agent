"""The interactive chat: a prompt_toolkit application at the bottom of the terminal (input rules,
the composer, the status bar) with the conversation printed above it as it happens.

The REPL owns no turn logic: `Host` runs turns and holds the turn state; this module turns keys
into host calls and host events into printed lines. Key bindings are one table (`_BINDINGS`), and
what a key does depends only on the host's state and the composer's text.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.agent import (
    EndReason,
    Event,
    ReasoningDelta,
    TextDelta,
    ToolFinished,
    ToolStarted,
    TurnEnded,
    UsageReported,
)
from hermes.cli.repl.host import BusyInput, Host, TurnState
from hermes.cli.repl.paste import Pastes, expand, normalize
from hermes.cli.repl.settings import Settings
from hermes.cli.slash.reply import Effect, Reply

if TYPE_CHECKING:
    from prompt_toolkit.application import Application
    from prompt_toolkit.key_binding import KeyPressEvent

    from hermes.agent import Session
    from hermes.cli.repl.conversation import Conversation
    from hermes.cli.repl.launch import Launch

_FORCE_EXIT_WINDOW = 2.0  # a second Ctrl+C this soon after the first leaves at once
_PUMP_INTERVAL = 0.05


@dataclass
class _Stream:
    """The answer being printed: whether its box is open and the line not yet ended."""

    open: bool = False
    pending: str = ""
    tools: int = 0
    started: float = 0.0


class Repl:
    def __init__(self, conversation: Conversation, launch: Launch, *, clock: Callable[[], float] = time.monotonic):
        self.conversation = conversation
        self.launch = launch
        self.view = conversation.view
        self.strings = conversation.strings
        self.settings = Settings.from_config(conversation.config, conversation.home.path)
        self.pastes = Pastes(conversation.home.path / "pastes", lines=self.settings.paste_lines,
                             chars=self.settings.paste_chars)
        self.host: Host | None = None
        self.app: Application[int] | None = None
        self.exit_code = 0
        self.delete_on_exit = False
        self._stream = _Stream()
        self._last_ctrl_c = 0.0
        self._clock = clock
        self._usage_prompt = 0

    # -- lifecycle --------------------------------------------------------------------------------

    def run(self) -> int:
        from prompt_toolkit.patch_stdout import patch_stdout

        session = self.conversation.open()
        self.host = Host(session, clock=self._clock)
        self.view.write(self.view.banner(self.conversation, session))
        if self.conversation.resumed and (line := self.conversation.resumed_line()):
            self.view.write(line.styled)
        self.view.write(self.view.welcome(self.settings))
        self.app = self._build()
        if self.launch.query:
            self._submit(self.launch.query)
        with patch_stdout(raw=True):
            self.app.run(pre_run=lambda: self.app.create_background_task(self._pump()) if self.app else None)
        self._finish(session)
        return self.exit_code

    def _finish(self, session: Session) -> None:
        host = self.host
        assert host is not None
        if host.busy:
            host.interrupt()
            while host.busy and (event := host.wait(5.0)) is not None:
                host.settle(event)
        session.close()
        title = self.view.session_title(self.conversation.home, session.id)
        self.view.write(self.view.exit_summary(session.id, host.stats(), self.conversation.elapsed(),
                                               self.conversation.profile_flag, title))

    # -- the application --------------------------------------------------------------------------

    def _build(self) -> Application[int]:
        from prompt_toolkit.application import Application
        from prompt_toolkit.history import FileHistory
        from prompt_toolkit.key_binding import KeyBindings
        from prompt_toolkit.keys import Keys
        from prompt_toolkit.layout import HSplit, Layout, Window
        from prompt_toolkit.layout.controls import FormattedTextControl
        from prompt_toolkit.widgets import TextArea

        self.input = TextArea(multiline=True, wrap_lines=True, prompt=self._prompt, dont_extend_height=True,
                              history=FileHistory(str(self.conversation.home.path / ".hermes_history")),
                              style="class:input-area")
        kb = KeyBindings()
        for keys, handler in self._bindings():
            kb.add(*keys)(handler)
        kb.add(Keys.BracketedPaste, eager=True)(self._on_paste)
        rule = "class:input-rule"
        body = HSplit([
            Window(FormattedTextControl(self._spinner), height=lambda: 1 if self._spinning() else 0),
            Window(FormattedTextControl(self._rule_top), height=1, style=rule),
            self.input,
            Window(char="─", height=1, style=rule),
            Window(FormattedTextControl(self._status), height=lambda: 0 if self.settings.statusbar_hidden else 1,
                   wrap_lines=False),
        ])
        from prompt_toolkit.styles import Style

        return Application(layout=Layout(body, focused_element=self.input), key_bindings=kb,
                           style=Style.from_dict(self.view.prompt_style()), full_screen=False,
                           mouse_support=False, erase_when_done=True)

    def _bindings(self) -> list[tuple[tuple[str, ...], Callable[[KeyPressEvent], None]]]:
        """The key table: Enter sends, Alt+Enter and Ctrl+J add a line, Ctrl+C stops or clears,
        Ctrl+D leaves on an empty composer, Esc Esc drops the draft, Ctrl+L repaints."""
        return [
            (("enter",), self._on_enter),
            (("escape", "enter"), self._on_newline),
            (("c-j",), self._on_newline),
            (("c-c",), self._on_ctrl_c),
            (("c-d",), self._on_ctrl_d),
            (("escape", "escape"), self._on_clear_draft),
            (("c-l",), lambda event: event.app.renderer.clear()),
        ]

    def _prompt(self) -> list[tuple[str, str]]:
        return self.view.prompt_fragments(busy=bool(self.host and self.host.busy))

    def _rule_top(self) -> list[tuple[str, str]]:
        width = self.app.output.get_size().columns if self.app else 80
        title = self.view.session_title(self.conversation.home, self.host.session.id) if self.host else None
        return self.view.input_rule(width, title)

    def _spinning(self) -> bool:
        return bool(self.host and self.host.state in (TurnState.RUNNING, TurnState.STOPPING))

    def _spinner(self) -> list[tuple[str, str]]:
        return self.view.spinner_fragments(self.host.turn_elapsed() if self.host else 0.0)

    def _status(self) -> list[tuple[str, str]]:
        width = self.app.output.get_size().columns if self.app else 80
        host = self.host
        busy = bool(host and host.busy)
        return self.view.status_fragments(
            width, model=host.session.route.model if host else "", busy=busy,
            prompt_tokens=self._usage_prompt, elapsed=self.conversation.elapsed(),
            turn=host.turn_elapsed() if host else 0.0, cwd=str(Path.cwd()))

    # -- keys -------------------------------------------------------------------------------------

    def _on_newline(self, event: KeyPressEvent) -> None:
        event.current_buffer.insert_text("\n")

    def _on_enter(self, event: KeyPressEvent) -> None:
        buffer = event.current_buffer
        if buffer.text.endswith("\\"):
            buffer.delete_before_cursor(1)
            buffer.insert_text("\n")
            return
        text = buffer.text
        if not text.strip():
            return
        buffer.append_to_history()
        buffer.reset()
        self._handle_input(text)

    def _on_ctrl_c(self, event: KeyPressEvent) -> None:
        host = self.host
        now = self._clock()
        if host is not None and host.busy:
            if now - self._last_ctrl_c < _FORCE_EXIT_WINDOW:
                self.view.write(self.strings("cli.tui.force_exiting"))
                self.exit_code = 130
                event.app.exit(result=130)
                return
            self._last_ctrl_c = now
            self.view.write(self.view.interrupting(self.strings("cli.tui.interrupting_again_hint")))
            host.interrupt()
            return
        if event.current_buffer.text:
            event.current_buffer.reset()
            return
        event.app.exit(result=0)

    def _on_ctrl_d(self, event: KeyPressEvent) -> None:
        if not event.current_buffer.text:
            event.app.exit(result=0)

    def _on_clear_draft(self, event: KeyPressEvent) -> None:
        event.current_buffer.reset()

    def _on_paste(self, event: KeyPressEvent) -> None:
        text = normalize(event.data or "")
        buffer = event.current_buffer
        if text and self.pastes.over_threshold(text) and not buffer.text.strip().startswith("/"):
            before = buffer.text[:buffer.cursor_position]
            buffer.insert_text(("\n" if before and not before.endswith("\n") else "") + self.pastes.collapse(text))
        else:
            buffer.insert_text(text)

    # -- input ------------------------------------------------------------------------------------

    def _handle_input(self, text: str) -> None:
        host = self.host
        assert host is not None
        if text.lstrip().startswith("/") and not text.lstrip().startswith("//"):
            self._slash(text.strip())
            return
        if host.busy:
            disposition = host.busy_input(expand(text), BusyInput.parse(self.settings.busy_input_mode))
            self.view.write(self.view.busy_disposition(disposition, text, first_tip=self.settings.take_busy_tip()))
            return
        self._submit(text)

    def _submit(self, text: str) -> None:
        host = self.host
        assert host is not None
        self.view.write(self.view.user_echo(text))
        self._stream = _Stream(started=self._clock())
        host.submit(expand(text))
        self._invalidate()

    def _slash(self, line: str) -> None:
        from hermes.cli.repl.slash_host import SlashHost
        from hermes.cli.slash.dispatch import dispatch

        reply = dispatch(line, SlashHost(self))
        if reply.lines:
            self.view.write(self.view.reply(reply))
        self._apply(reply)

    def _apply(self, reply: Reply) -> None:
        host = self.host
        assert host is not None
        effect = reply.effect
        if effect is Effect.EXIT:
            self.delete_on_exit = reply.payload == "delete"
            if self.app is not None:
                self.app.exit(result=0)
        elif effect is Effect.SUBMIT:
            self._submit(reply.payload) if not host.busy else host.pending.append(reply.payload)
        elif effect is Effect.QUEUE:
            host.pending.append(reply.payload)
        elif effect is Effect.STEER:
            if not host.session.steer(reply.payload):
                host.pending.append(reply.payload)
        elif effect is Effect.INTERRUPT:
            host.interrupt()
        elif effect in (Effect.NEW_SESSION, Effect.CLEAR):
            self._new_session(reply.payload, clear=effect is Effect.CLEAR)
        elif effect is Effect.REDRAW and self.app is not None:
            self.app.renderer.clear()

    def _new_session(self, title: str, *, clear: bool) -> None:
        from hermes.cli.repl.launch import Resolved, Target

        host = self.host
        assert host is not None
        if host.busy:
            host.interrupt()
        host.session.close()
        self.conversation.target = Resolved(Target.NEW)
        self.host = Host(self.conversation.open(), clock=self._clock)
        if clear and self.app is not None:
            self.app.renderer.clear()
        self.view.write(self.view.new_session_line(self.host.session.id, title))

    # -- events -----------------------------------------------------------------------------------

    async def _pump(self) -> None:
        """Drain the host's events onto the screen; repaint the chrome when something changed, and
        once a second for its clocks (a quiet screen stays quiet between ticks)."""
        tick = self._clock()
        while True:
            host, changed = self.host, False
            while host is not None and (event := host.wait(0)) is not None:
                host.settle(event)
                self._render(event)
                changed = True
                if isinstance(event, TurnEnded) and host.pending and self.app is not None:
                    self._submit(host.pending.popleft())
            spinning = self._spinning()
            if changed or spinning or self._clock() - tick >= 1.0:
                tick = self._clock()
                self._invalidate()
            await asyncio.sleep(_PUMP_INTERVAL if spinning or changed else 0.2)

    def _render(self, event: Event) -> None:
        view, stream = self.view, self._stream
        if isinstance(event, TextDelta):
            if not stream.open:
                self.view.write(view.answer_open())
                stream.open = True
            stream.pending += event.text
            *done, stream.pending = stream.pending.split("\n")
            for line in done:
                self.view.write(view.answer_line(line))
        elif isinstance(event, ReasoningDelta):
            return
        elif isinstance(event, ToolStarted):
            self._close_answer()
        elif isinstance(event, ToolFinished):
            stream.tools += 1
            row = view.tool_row(event.call, event.status, event.content, self.settings.tool_progress)
            if row:
                self.view.write(row)
        elif isinstance(event, UsageReported):
            self._usage_prompt = getattr(event.usage, "prompt_tokens", 0) or self._usage_prompt
        elif isinstance(event, TurnEnded):
            result = event.result
            if result.reason is EndReason.ANSWER and not stream.open and result.text:
                self.view.write(view.answer(result.text))
            else:
                self._close_answer()
            if result.reason not in (EndReason.ANSWER, EndReason.INTERRUPTED) and result.error:
                self.view.write(view.error_line(result.error))
            self.view.write(view.turn_footer(self._clock() - stream.started, stream.tools))

    def _close_answer(self) -> None:
        stream = self._stream
        if stream.open:
            if stream.pending:
                self.view.write(self.view.answer_line(stream.pending))
            self.view.write(self.view.rule())
            stream.open, stream.pending = False, ""

    def _invalidate(self) -> None:
        if self.app is not None:
            self.app.invalidate()


def run(conversation: Conversation, launch: Launch) -> int:
    return Repl(conversation, launch).run()


__all__ = ["Repl", "run"]
