"""The interactive chat: a prompt_toolkit application at the bottom of the terminal (the composer
between two rules, the status line) with the conversation printed above it as it happens.

The REPL owns no turn logic: `Host` runs turns and holds the turn state; this module turns keys
into host calls and host events into printed lines. Key bindings are one table (`_bindings`), and
what a key does depends only on the host's state and the composer's text.
"""

from __future__ import annotations

import asyncio
import threading
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from hermes.cli.repl import chrome, markdown
from hermes.cli.repl.host import BusyInput, Disposition, Host, TurnState
from hermes.cli.repl.paste import Pastes, expand, normalize
from hermes.cli.repl.settings import Settings
from hermes.cli.repl.toolrows import Tally, rows
from hermes.slash.reply import Confirm, Effect, Reply

if TYPE_CHECKING:
    from prompt_toolkit.application import Application
    from prompt_toolkit.formatted_text import StyleAndTextTuples
    from prompt_toolkit.key_binding import KeyPressEvent
    from prompt_toolkit.layout import Container

    from hermes.agent import Event, Session, ToolFinished, TurnEnded, UsageReported
    from hermes.cli.repl.conversation import Conversation
    from hermes.cli.repl.launch import Launch

_FORCE_EXIT_WINDOW = 2.0  # a second Ctrl+C this soon after the first leaves at once
_PUMP_INTERVAL = 0.05


@dataclass
class _Turn:
    """The turn being printed: its answer stream, its tool calls in flight, what it did."""

    started: float
    stream: markdown.Stream | None = None
    tally: Tally = field(default_factory=Tally)
    calls: dict[str, float] = field(default_factory=dict)   # tool call id -> when it started
    rows: list[Mapping[str, Any]] = field(default_factory=list)
    anchor: int | None = None                               # tokens of the turn's first model call
    asked: float = 0.0                                      # when the current model call was sent
    redirected: list[str] = field(default_factory=list)     # text that interrupted this turn


@dataclass
class _Meter:
    """What the status line reports about the conversation so far."""

    context: int | None = None
    estimated: bool = False
    prompt: int | None = None          # the last request's prompt tokens (`/usage`)
    latencies: list[float] = field(default_factory=list)
    outputs: list[int] = field(default_factory=list)
    prompt_started: float | None = None
    prompt_seconds: float | None = None
    answered_at: float | None = None


class Repl:
    def __init__(self, conversation: Conversation, launch: Launch, *, clock: Callable[[], float] = time.monotonic):
        from hermes.cli.repl.tips import random_placeholder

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
        self.example = random_placeholder(self.strings)
        self._turn = _Turn(started=clock())
        self._meter = _Meter()
        self._confirm: Confirm | None = None
        self._gap = False           # a closing rule owes a blank row to whatever prints next
        self._last_ctrl_c = 0.0
        self._window: int | None = None
        self._clock = clock
        self.session_id = ""
        self._opener = threading.Thread(target=self._open, name="hermes-open", daemon=True)
        self._opened: Session | None = None
        self._open_error = ""

    # -- lifecycle --------------------------------------------------------------------------------

    def run(self) -> int:
        """Print the banner and draw the prompt first; a new session opens behind it (Session.open
        reads the prompt's files and probes the toolchain), and the first message waits for it."""
        from prompt_toolkit.patch_stdout import patch_stdout

        from hermes.cli.repl.tips import random_tip

        session = self.conversation.open() if self.conversation.resumed else None
        if session is not None:
            self._adopt(session)
        else:
            self.conversation.seed_skills()
        self.session_id = session.id if session else f"{datetime.now():%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:6]}"
        if room := self.view.make_room():
            self.view.write(room)
        model = session.route.model if session else self.conversation.model
        self.view.write(self.view.banner(self.conversation, model=model, session_id=self.session_id,
                                         surface=session.surface if session else None))
        if session is not None:
            self._show_resumed(session)
        self.view.write(self.view.welcome(random_tip(self.strings)))
        self.app = self._build()
        if self.launch.query:
            self._submit(self.launch.query)
        with patch_stdout(raw=True):
            self.app.run(pre_run=self._start)
        self._finish()
        return self.exit_code

    def _start(self) -> None:
        """Start the event pump, and open the session once the prompt has been drawn."""
        app = self.app
        if app is None:
            return
        app.create_background_task(self._pump())
        if self.host is not None:
            return

        def drawn(_: object) -> None:
            app.after_render -= drawn
            if self._opener.ident is None:
                self._opener.start()

        app.after_render += drawn

    def _open(self) -> None:
        try:
            self._opened = self.conversation.open(self.session_id)
        except Exception as error:  # shown in the transcript; the chat cannot start without it
            self._open_error = f"{type(error).__name__}: {error}"

    def _ready(self, *, wait: bool) -> Host | None:
        """The host once the session is open (*wait*: block until it is); None while it opens or when
        it failed (the failure is printed once and the chat ends)."""
        if self.host is None and (wait or not self._opener.is_alive()):
            if wait and self._opener.ident is None:
                self._opener.start()   # asked for before the prompt was drawn (a `-q` seed)
            if self._opener.ident is not None:
                self._opener.join()
            if self._opened is not None:
                self._adopt(self._opened)
            elif self._open_error and self.app is not None:
                self.view.write(self.view.error_line(self._open_error))
                self._open_error = ""
                self.exit_code = 1
                self.app.exit(result=1)
        return self.host

    def _adopt(self, session: Session) -> None:
        self.host = Host(session, clock=self._clock)

    def _show_resumed(self, session: Session) -> None:
        line = self.conversation.resumed_line()
        if line is not None:
            self.view.write(line.styled)
        entries, skipped = recap_entries(session.transcript.messages, self.conversation.config)
        if entries:
            self.view.write(self.view.recap(entries, skipped))

    def _finish(self) -> None:
        host = self._ready(wait=True) if self._opener.ident is not None or self.host else None
        if host is not None and host.busy:
            host.interrupt()
            while host.busy and (event := host.wait(5.0)) is not None:
                host.settle(event)
        self.view.write(self.view.shutting_down())
        if host is None:
            self.view.write(self.view.clear_terminal() + self.view.goodbye())
            return
        session = host.session
        session.close()
        title = self.view.session_title(self.conversation.home, session.id)
        self.view.write(self.view.clear_terminal() + self.view.exit_summary(
            session.id, host.stats(), self.conversation.elapsed(), self.conversation.profile_flag, title))

    # -- the application --------------------------------------------------------------------------

    def _build(self) -> Application[int]:
        from prompt_toolkit.application import Application
        from prompt_toolkit.key_binding import KeyBindings
        from prompt_toolkit.keys import Keys
        from prompt_toolkit.layout import Layout
        from prompt_toolkit.styles import Style

        kb = KeyBindings()
        for keys, handler, condition in self._bindings():
            kb.add(*keys, filter=condition)(handler)
        kb.add(Keys.BracketedPaste, eager=True)(self._on_paste)
        return Application(layout=Layout(self._layout(), focused_element=self.input), key_bindings=kb,
                           style=Style.from_dict(self.view.prompt_style()), full_screen=False,
                           mouse_support=False, erase_when_done=True)

    def _layout(self) -> Container:
        from prompt_toolkit.filters import Condition
        from prompt_toolkit.history import FileHistory
        from prompt_toolkit.layout import ConditionalContainer, HSplit, Window
        from prompt_toolkit.layout.controls import FormattedTextControl
        from prompt_toolkit.layout.menus import CompletionsMenu
        from prompt_toolkit.layout.processors import AfterInput, ConditionalProcessor
        from prompt_toolkit.widgets import TextArea

        from hermes.cli.repl.completion import SlashCompleter

        self.input = TextArea(multiline=True, wrap_lines=True, prompt=self._prompt, dont_extend_height=True,
                              history=FileHistory(str(self.conversation.home.path / ".hermes_history")),
                              completer=SlashCompleter(self.strings), complete_while_typing=True,
                              style="class:input-area")
        empty = Condition(lambda: not self.input.buffer.text)
        processors = self.input.control.input_processors
        assert processors is not None  # TextArea always builds its processor list
        processors.append(
            ConditionalProcessor(AfterInput(self._placeholder, style="class:placeholder"), filter=empty))
        rule = "class:input-rule"
        status = ConditionalContainer(Window(FormattedTextControl(self._status), height=1, wrap_lines=False),
                                      filter=Condition(lambda: not self.settings.statusbar_hidden))
        top = Window(FormattedTextControl(self._rule_top), height=1, wrap_lines=False)
        queued = Condition(lambda: bool(self.host and self.host.pending))
        dock = ConditionalContainer(Window(FormattedTextControl(self._queue), wrap_lines=False,
                                           dont_extend_height=True), filter=queued)
        bottom = Window(char="─", height=1, style=rule)
        menu = CompletionsMenu(max_height=12, scroll_offset=1)
        if self.view.classic:
            return HSplit([dock, status, Window(char="─", height=1, style=rule), self.input, bottom, menu])
        return HSplit([dock, top, self.input, bottom, menu, status])

    def _bindings(self) -> list[tuple[tuple[str, ...], Callable[[KeyPressEvent], None], Any]]:
        """The key table: Enter sends, Alt+Enter and Ctrl+J add a line, Tab queues while a turn runs,
        Up/Down browse history, Ctrl+C stops or clears, Ctrl+D leaves on an empty composer, Esc Esc
        drops the draft, Ctrl+L repaints."""
        from prompt_toolkit.filters import Condition, has_completions

        queueable = Condition(lambda: bool(self.host and self.host.busy and self.input.buffer.text.strip()
                                           and not self.input.buffer.text.lstrip().startswith(("/", "!"))))
        return [
            (("enter",), self._on_enter, True),
            (("escape", "enter"), self._on_newline, True),
            (("c-j",), self._on_newline, True),
            (("tab",), self._on_tab_queue, queueable & ~has_completions),
            (("up",), lambda event: event.current_buffer.auto_up(count=event.arg), True),
            (("down",), lambda event: event.current_buffer.auto_down(count=event.arg), True),
            (("c-c",), self._on_ctrl_c, True),
            (("c-d",), self._on_ctrl_d, True),
            (("escape", "escape"), self._on_clear_draft, True),
            (("c-l",), lambda event: event.app.renderer.clear(), True),
        ]

    # -- chrome ---------------------------------------------------------------------------------

    def _prompt(self) -> StyleAndTextTuples:
        return _formatted(self.view.prompt_fragments(busy=bool(self.host and self.host.busy)))

    def _placeholder(self) -> str:
        busy = bool(self.host and self.host.busy)
        return chrome.placeholder(busy, self.settings.busy_input_mode, self.example, self.strings, self.view.classic)

    def _width(self) -> int:
        return self.app.output.get_size().columns if self.app else 80

    def _snapshot(self) -> chrome.Snapshot:
        host, meter, now = self.host, self._meter, self._clock()
        busy = bool(host and host.busy)
        title = self.settings.get("pending_title") or self.view.session_title(self.conversation.home, self.session_id)
        latency = sum(meter.latencies) / len(meter.latencies) if meter.latencies else None
        velocity = sum(meter.outputs) / sum(meter.latencies) if meter.latencies and sum(meter.latencies) else None
        prompt = now - meter.prompt_started if busy and meter.prompt_started is not None else meter.prompt_seconds
        return chrome.Snapshot(
            width=self._width(), model=host.session.route.model if host else self.conversation.model, busy=busy,
            busy_mode=self.settings.busy_input_mode, session_seconds=self.conversation.elapsed(),
            prompt_seconds=prompt, idle_seconds=None if busy or meter.answered_at is None else now - meter.answered_at,
            context_tokens=meter.context, context_length=self._context_length(), estimated=meter.estimated,
            latency=latency, velocity=velocity, cwd=str(Path.cwd()), title=title or "",
            activity=self.strings("cli.modern.working"), classic=self.view.classic)

    def _context_length(self) -> int:
        if self._window is None:
            from hermes.agent import CompactionPolicy
            from hermes.core.config.store import Config

            self._window = CompactionPolicy.from_config(Config(dict(self.conversation.config))).context_length
        return self._window

    def _rule_top(self) -> StyleAndTextTuples:
        skin = self.view.skin
        return _formatted(chrome.top_rule(self._snapshot(), time.monotonic(), skin.color("ui_accent", "#FFBF00"),
                                          skin.color("ui_label", "#DAA520")))

    def _queue(self) -> StyleAndTextTuples:
        size = self.app.output.get_size() if self.app else None
        queued = list(self.host.pending) if self.host else []
        return _formatted(chrome.queue_dock(queued, size.columns if size else 80, size.rows if size else 24,
                                            self.strings))

    def _status(self) -> StyleAndTextTuples:
        snap = self._snapshot()
        return _formatted(chrome.status_bar(snap, self.strings) if self.view.classic
                          else chrome.status_line(snap, self.strings))

    # -- keys -------------------------------------------------------------------------------------

    def _on_newline(self, event: KeyPressEvent) -> None:
        event.current_buffer.insert_text("\n")

    def _on_enter(self, event: KeyPressEvent) -> None:
        buffer = event.current_buffer
        if buffer.complete_state is not None and buffer.complete_state.current_completion is not None:
            buffer.apply_completion(buffer.complete_state.current_completion)
            return
        if buffer.text.endswith("\\"):
            buffer.delete_before_cursor(1)
            buffer.insert_text("\n")
            return
        text = buffer.text
        if not text.strip():
            return
        buffer.reset(append_to_history=True)
        self._handle_input(text)

    def _on_tab_queue(self, event: KeyPressEvent) -> None:
        buffer = event.current_buffer
        text = buffer.text.strip()
        buffer.reset(append_to_history=True)
        self._busy_input(text, BusyInput.QUEUE)

    def _on_ctrl_c(self, event: KeyPressEvent) -> None:
        host = self.host
        now = self._clock()
        if host is not None and host.busy and not event.current_buffer.text:
            if now - self._last_ctrl_c < _FORCE_EXIT_WINDOW:
                self.view.write(self.view.force_exiting())
                self.exit_code = 130
                event.app.exit(result=130)
                return
            self._last_ctrl_c = now
            self.view.write(self.view.interrupting(again=True))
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
        host = self._ready(wait=True)
        if host is None:
            return
        if self._confirm is not None:  # the answer to a destructive command's question
            self._answer_confirm(text)
            return
        if text.lstrip().startswith("/") and not text.lstrip().startswith("//"):
            self._slash(text.strip())
            return
        if host.busy:
            self._busy_input(text, BusyInput.parse(self.settings.busy_input_mode))
            return
        self._submit(text)

    def _busy_input(self, text: str, mode: BusyInput) -> None:
        host = self.host
        assert host is not None
        disposition = host.busy_input(expand(text), mode)
        if disposition is Disposition.INTERRUPTED:
            self._turn.redirected.append(expand(text))
        self.view.write(self.view.busy_disposition(disposition, text))
        if self.settings.take_busy_tip():
            self.view.write(self.view.busy_tip(disposition))
        self._invalidate()

    def _submit(self, text: str) -> None:
        host = self._ready(wait=True)
        if host is None:
            return
        full = expand(text)
        self.view.write(self.view.user_echo(full))
        self._gap = not self.view.classic
        now = self._clock()
        self._turn = _Turn(started=now, asked=now)
        self._meter.prompt_started = now
        host.submit(full)
        self._invalidate()

    def _slash(self, line: str) -> None:
        from hermes.cli.repl.slash_host import SlashHost
        from hermes.cli.slash import HANDLERS
        from hermes.slash import dispatch

        if not (self.host and self.host.busy):  # a command typed while a turn runs is not echoed
            self.view.write(self.view.slash_echo(line))
        reply = dispatch(line, SlashHost(self), HANDLERS)
        if reply.lines and reply.effect is not Effect.SUBMIT:  # a submit's lines follow its message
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
        elif effect in (Effect.SUBMIT, Effect.QUEUE):  # a queued prompt goes at once when nothing runs
            self._submit(reply.payload) if not host.busy else host.pending.append(reply.payload)
            if effect is Effect.SUBMIT and reply.lines:  # what /retry says follows the message it sends again
                self.view.write(self.view.reply(reply))
        elif effect is Effect.CONFIRM and reply.confirm is not None:
            self._confirm = reply.confirm
            self.view.write(self.view.reply(_confirm_lines(reply.confirm)))
        elif effect is Effect.RESUME:
            self._switch(reply.payload)
        elif effect is Effect.STEER:
            if not host.session.steer(reply.payload):
                host.pending.append(reply.payload)
        elif effect is Effect.INTERRUPT:
            host.interrupt()
        elif effect in (Effect.NEW_SESSION, Effect.CLEAR):
            self._new_session(reply.payload, clear=effect is Effect.CLEAR)
        elif effect is Effect.REDRAW and self.app is not None:
            self.app.renderer.clear()
        elif effect is Effect.DRAFT:  # editable, not sent (`/undo`)
            self.input.buffer.text = reply.payload
            self.input.buffer.cursor_position = len(reply.payload)

    def _answer_confirm(self, text: str) -> None:
        from hermes.cli.repl.slash_host import SlashHost
        from hermes.cli.slash import HANDLERS
        from hermes.slash import answer

        confirm, self._confirm = self._confirm, None
        assert confirm is not None
        reply = answer(confirm, text, SlashHost(self), HANDLERS)
        if reply.lines:
            self.view.write(self.view.reply(reply))
        self._apply(reply)

    def _switch(self, session_id: str) -> None:
        """`/resume`: the stored conversation *session_id* replaces this one, its recap shown."""
        from hermes.cli.repl.launch import Resolved, Target

        host = self.host
        assert host is not None
        if host.busy:
            host.interrupt()
        host.session.close()
        self.conversation.target = Resolved(Target.FOUND, session_id)
        self.host = Host(self.conversation.open(), clock=self._clock)
        self.session_id = self.host.session.id
        self._meter = _Meter()
        if (line := self.conversation.resumed_line()) is not None:
            self.view.write(line.styled)

    def _new_session(self, title: str, *, clear: bool) -> None:
        """Start over (`/new`, `/clear`); the reply already said so, and *title* waits as the pending
        title until the new conversation's first message."""
        from hermes.cli.repl.launch import Resolved, Target

        host = self.host
        assert host is not None
        if host.busy:
            host.interrupt()
        host.session.close()
        self.conversation.target = Resolved(Target.NEW)
        self.host = Host(self.conversation.open(), clock=self._clock)
        self.session_id = self.host.session.id
        self._meter = _Meter()
        if clear and self.app is not None:
            self.app.renderer.clear()

    # -- events -----------------------------------------------------------------------------------

    async def _pump(self) -> None:
        """Drain the host's events onto the screen; repaint the chrome when something changed and,
        while a turn runs, for the spinner and its clocks. An idle screen stays quiet: its clocks
        catch up on the next repaint."""
        while True:
            host, changed = self._ready(wait=False), False
            while host is not None and (event := host.wait(0)) is not None:
                host.settle(event)
                self._render(event)
                changed = True
                if _ended(event) and host.pending and self.app is not None:
                    self._next_pending(host)
            spinning = self._spinning()
            if changed or spinning:
                self._invalidate()
            await asyncio.sleep(_PUMP_INTERVAL if spinning or changed else 0.2)

    def _next_pending(self, host: Host) -> None:
        text = host.pending.popleft()
        if self._turn.redirected:
            self.view.write(self.view.sending_after_interrupt(self._turn.redirected))
        self._submit(text)

    def _spinning(self) -> bool:
        return bool(self.host and self.host.state in (TurnState.RUNNING, TurnState.STOPPING))

    def _print(self, text: str, *, pay_gap: bool = False) -> None:
        """Print *text*; a row that settles the blank owed by a closing rule leads with it."""
        if pay_gap and self._gap:
            text = "\n" + text
        if pay_gap:
            self._gap = False
        self.view.write(text)

    def _render(self, event: Event) -> None:
        from hermes.agent import RowStored, TextDelta, ToolFinished, ToolStarted, TurnEnded, UsageReported

        turn = self._turn
        if isinstance(event, TextDelta):
            self._stream_text(event.text)
        elif isinstance(event, ToolStarted):
            self._close_answer()
            turn.calls[event.call.id] = self._clock()
        elif isinstance(event, ToolFinished):
            self._tool_finished(event)
        elif isinstance(event, UsageReported):
            self._usage(event)
        elif isinstance(event, RowStored):
            turn.rows.append(event.row)
        elif isinstance(event, TurnEnded):
            self._turn_ended(event)

    def _stream_text(self, text: str) -> None:
        turn = self._turn
        if turn.stream is None:
            text = text.lstrip("\n")
            if not text:
                return
            self._print(self.view.answer_open())
            self._gap = False
            turn.stream = markdown.Stream(room=max(20, self._width() - 2), strip_markers=self._strip_markdown())
        for line in turn.stream.feed(text):
            self.view.write(self.view.answer_line(line))

    def _strip_markdown(self) -> bool:
        display = self.conversation.config.get("display")
        mode = display.get("final_response_markdown") if isinstance(display, Mapping) else None
        return str(mode or "strip").strip().lower() == "strip"

    def _close_answer(self) -> None:
        stream = self._turn.stream
        if stream is None:
            return
        for line in stream.close():
            self.view.write(self.view.answer_line(line))
        self.view.write(self.view.answer_close())
        self._turn.stream = None
        self._gap = not self.view.classic

    def _tool_finished(self, event: ToolFinished) -> None:
        turn = self._turn
        started = turn.calls.pop(event.call.id, self._clock())
        turn.asked = self._clock()
        failed = event.status.value != "ok"
        turn.tally.record(event.call.name, failed or _failed(event.call.name, event.content))
        if self.settings.tool_progress == "off":
            return
        found = rows(event.call.name, event.call.arguments, event.content, failed, self.strings,
                     emojis=self.view.skin.tool_emojis)
        self._print(self.view.tool_rows(found, self._clock() - started), pay_gap=True)

    def _usage(self, event: UsageReported) -> None:
        turn, meter, usage = self._turn, self._meter, event.usage
        meter.latencies.append(max(self._clock() - turn.asked, 0.001))
        meter.outputs.append(usage.completion_tokens)
        if turn.anchor is None:
            turn.anchor = usage.prompt_tokens + usage.completion_tokens
            turn.rows = turn.rows[:1]   # the anchor prices the request: rows stored before it
        meter.context, meter.estimated = usage.prompt_tokens, False   # the turn's own count, until it ends
        meter.prompt = usage.prompt_tokens

    def _turn_ended(self, event: TurnEnded) -> None:
        from hermes.agent import EndReason

        turn, meter, result = self._turn, self._meter, event.result
        if result.reason is EndReason.ANSWER and turn.stream is None and result.text:
            self._stream_text(result.text + "\n")
        self._close_answer()
        if result.reason is EndReason.INTERRUPTED and not turn.calls:
            self.view.write(self.view.interrupted_call())
        elif result.reason not in (EndReason.ANSWER, EndReason.INTERRUPTED) and result.error:
            self.view.write(self.view.error_line(result.error))
        now = self._clock()
        if summary := turn.tally.summary(now - turn.started):
            self._print(self.view.turn_footer(summary), pay_gap=True)
        self._account(turn)
        meter.prompt_seconds = now - (meter.prompt_started or turn.started)
        meter.answered_at = now
        self._store_pending_title()

    def _store_pending_title(self) -> None:
        """A title named before the first message (`/title`) is stored once the conversation has a row."""
        title = self.settings.get("pending_title")
        host = self.host
        if not title or host is None:
            return
        from hermes.store.sessions import SessionStore, TitleRefused, open_state

        db = open_state(self.conversation.home.path)
        try:
            if SessionStore(db).rename(host.session.id, str(title)):
                self.settings.set("pending_title", None)
        except TitleRefused as refused:
            self.settings.set("pending_title", None)
            self.view.write(self.view.error_line(str(refused)))
        finally:
            db.close()

    def _account(self, turn: _Turn) -> None:
        """The context the next request will carry: the turn's first count plus a rough estimate of
        the rows stored after its reply (four bytes a token)."""
        meter = self._meter
        if turn.anchor is None:
            meter.context = meter.context or 0
            return
        later = turn.rows[2:]
        meter.context = turn.anchor + sum((len(str(dict(row))) + 3) // 4 for row in later)
        meter.estimated = bool(later)

    def _invalidate(self) -> None:
        if self.app is not None:
            self.app.invalidate()


def _ended(event: Event) -> bool:
    from hermes.agent import TurnEnded

    return isinstance(event, TurnEnded)


def _formatted(fragments: list[tuple[str, str]]) -> StyleAndTextTuples:
    """(style, text) pairs as prompt_toolkit's fragment list type."""
    return cast("StyleAndTextTuples", fragments)


def _failed(name: str, content: str) -> bool:
    from hermes.cli.repl.toolrows import failure

    return failure(name, content, False, lambda key, **_: key) is not None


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


def run(conversation: Conversation, launch: Launch) -> int:
    return Repl(conversation, launch).run()


def _confirm_lines(confirm: Confirm) -> Reply:
    """A destructive command's question as lines; the next line typed answers it (a choice's number
    or key; anything else cancels)."""
    from hermes.slash.reply import Span, Tone

    lines: list[tuple[Span, ...]] = [(), (Span("  "), Span(confirm.title, Tone.ACCENT)),
             *((Span("  "), Span(row)) for row in confirm.detail.split("\n")), ()]
    lines += [(Span(f"    {n}. "), Span(choice.label, Tone.BOLD), Span(f"  {choice.detail}", Tone.DIM))
              for n, choice in enumerate(confirm.choices, 1)]
    return Reply(tuple(lines))


__all__ = ["Repl", "run"]
