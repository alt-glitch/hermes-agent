"""The interactive chat: a prompt_toolkit application at the bottom of the terminal (the composer
between two rules, the status line) with the conversation printed above it as it happens.

The REPL owns no turn logic: `Host` runs turns and holds the turn state; this module turns keys
into host calls and host events into printed lines. Key bindings are one table (`_bindings`), and
what a key does depends only on the host's state and the composer's text.
"""

import asyncio
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from prompt_toolkit.application import Application
from prompt_toolkit.filters import Always, Condition, FilterOrBool, has_completions, to_filter
from prompt_toolkit.history import FileHistory
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.keys import Keys
from prompt_toolkit.layout import ConditionalContainer, HSplit, Layout, Window
from prompt_toolkit.layout.controls import FormattedTextControl
from prompt_toolkit.layout.menus import CompletionsMenu
from prompt_toolkit.layout.processors import AfterInput, ConditionalProcessor
from prompt_toolkit.patch_stdout import patch_stdout
from prompt_toolkit.styles import Style
from prompt_toolkit.widgets import TextArea

from hermes.cli.repl.completion import SlashCompleter
from hermes.cli.repl.display import chrome, markdown
from hermes.cli.repl.display.tips import random_placeholder, random_tip
from hermes.cli.repl.display.toolrows import Tally, failure, rows
from hermes.cli.repl.host import BusyInput, Disposition, Host, TurnState
from hermes.cli.repl.launch import new_session_id
from hermes.cli.repl.modals import KEYS
from hermes.cli.repl.paste import Pastes, expand, normalize
from hermes.cli.repl.prompts import Prompts
from hermes.cli.repl.settings import Settings
from hermes.cli.repl.titling import Titler
from hermes.cli.repl.voice import Voice
from hermes.core import units
from hermes.core.owner import Background
from hermes.core.units import EpochSeconds
from hermes.model import cached_windows, context_window
from hermes.slash.reply import Confirm, Effect, Reply, SkillLine

if TYPE_CHECKING:
    from prompt_toolkit.formatted_text import StyleAndTextTuples
    from prompt_toolkit.key_binding import KeyPressEvent
    from prompt_toolkit.layout import Container

    from hermes.agent import Event, OpenQuestion, Session, ToolFinished, TurnEnded, UsageReported
    from hermes.cli.repl.conversation import Conversation
    from hermes.cli.repl.launch import Launch
    from hermes.core.ids import SessionId

_FORCE_EXIT_WINDOW = 2.0  # a second Ctrl+C this soon after the first leaves at once
_PUMP_INTERVAL = 0.05


@dataclass
class _Turn:
    """The turn being printed: its answer stream, its tool calls in flight, what it did."""

    started: float
    stream: markdown.Stream | None = None
    tally: Tally = field(default_factory=Tally)
    calls: dict[str, float] = field(default_factory=dict)   # tool call id -> when it started
    asked: float = 0.0                                      # when the current model call was sent
    redirected: list[str] = field(default_factory=list)     # text that interrupted this turn
    text: str = ""                                          # what the user sent
    spoken: bool = False
    titled: bool = False                                    # its conversation was offered a title
    stopped_in_tool: bool = False                           # Ctrl+C came while a tool ran, not a model call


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
    prompt_total: int = 0              # prompt tokens of every model call, and how many the cache served
    cached_total: int = 0
    baseline: tuple[str, int, int] | None = None   # (model, prompt, cached) when the cache regime began

    def count(self, model: str, prompt: int, cached: int) -> None:
        """One model call's prompt tokens; a new model starts a new cache regime, as `main` rebases."""
        if self.baseline is None or self.baseline[0] != model:
            self.baseline = (model, self.prompt_total, self.cached_total)
        self.prompt_total += prompt
        self.cached_total += cached

    def cache_hit(self) -> float | None:
        """Percent of prompt tokens the provider's cache served in this regime; None until some were."""
        if self.baseline is None:
            return None
        prompt, cached = self.prompt_total - self.baseline[1], self.cached_total - self.baseline[2]
        return max(0.0, min(100.0, cached / prompt * 100)) if prompt > 0 and cached > 0 else None


class Repl:
    def __init__(self, conversation: Conversation, launch: Launch, *, clock: Callable[[], float] = time.monotonic):
        self.conversation = conversation
        self.launch = launch
        self.view = conversation.view
        self.strings = conversation.strings
        self.speech = Voice(conversation)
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
        self.prompts = Prompts(self.strings, self.view.skin, conversation.config, clock=clock)
        self.titler = Titler(conversation.home.path, self._titled)
        self._gap = False           # a closing rule owes a blank row to whatever prints next
        self._last_ctrl_c = 0.0
        self._window: tuple[tuple[str, str, str] | None, int] | None = None   # (route, its window)
        self._clock = clock
        self.session_id = ""
        self._gateway_asked = False
        self._opener = threading.Thread(target=self._open, name="hermes-open", daemon=True)
        self._opened: Session | None = None
        self._ready_at: EpochSeconds | None = None
        self._open_error = ""

    # -- lifecycle --------------------------------------------------------------------------------

    def run(self) -> int:
        """Print the banner and draw the prompt first; a new session opens behind it (Session.open
        reads the prompt's files and probes the toolchain), and the first message waits for it."""
        from hermes.cli.repl import consent, retention

        consent.offer_before_chat(self.conversation.home, self.conversation.environ, query=self.launch.query,
                                  ignore_user_config=self.launch.options.ignore_user_config)
        session = self.conversation.open(ask=_on_screen) if self.conversation.resumed else None
        if session is not None:
            self._adopt(session)
        else:
            self.conversation.seed_skills()
        self.session_id = session.id if session else new_session_id()
        if room := self.view.make_room():
            self.view.write(room)
        model = session.route.model if session else self.conversation.model
        self.view.write(self.view.banner(self.conversation, model=model, session_id=self.session_id,
                                         surface=session.surface if session else None))
        jobs = Background("hermes-repl")   # what the REPL starts beside its prompt, ended when it exits
        retention.offer_before_chat(self.conversation, query=self.launch.query, jobs=jobs)
        if session is not None:
            self._show_resumed(session)
        from hermes.model.runtimes import left_out_notice
        from hermes.plugins import previous_api_notice

        notes = previous_api_notice(self.conversation.home).splitlines()
        if runtime_note := left_out_notice(self.conversation.config):
            notes.append(runtime_note)
        for note in notes:
            self.view.write(self.view.prompt_line(note))
        self.view.write(self.view.welcome(random_tip(self.strings)))
        self.app = self._build()
        if self.launch.query:
            self._submit(self.launch.query, images=self.launch.images)
        try:
            with patch_stdout(raw=True):
                self.app.run(pre_run=self._start)
        finally:
            self.speech.close()
            jobs.close()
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
            self._ready_at = units.epoch_seconds(time.time())   # the first prompt is on screen
            if self._opener.ident is None:
                self._opener.start()

        app.after_render += drawn

    def _open(self) -> None:
        if not self._gateway_asked:  # at start only, as main's REPL ensures its gateway once
            from hermes.cli.gateway_demand import ensure_behind

            self._gateway_asked = True
            ensure_behind(self.conversation.home, self.conversation.environ)
        try:
            self._opened = self.conversation.open(self.session_id, ask=_on_screen)
        except Exception as error:  # shown in the transcript; the chat cannot start without it
            self._open_error = f"{type(error).__name__}: {error}"
        if self._ready_at is not None:
            self.conversation.ready(self._ready_at)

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
        entries, skipped = self.view.recap_entries(session.transcript.messages, self.conversation.config)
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
            self.conversation.close()
            self.view.write(self.view.clear_terminal() + self.view.goodbye())
            return
        session = host.session
        session.end("cli_close")
        session.close()
        self.conversation.close()
        title = self.view.session_title(self.conversation.home, session.id, fresh=True)
        self.view.write(self.view.clear_terminal() + self.view.exit_summary(
            session.id, host.stats(), self.conversation.elapsed(), self.conversation.profile_flag, title))

    # -- the application --------------------------------------------------------------------------

    def _build(self) -> Application[int]:
        kb = KeyBindings()
        free = Condition(lambda: not self.prompts.shown)
        for keys, handler, condition in self._bindings():
            kb.add(*keys, filter=to_filter(condition) & free if keys != ("c-c",) else condition)(handler)
        kb.add(Keys.BracketedPaste, eager=True, filter=~Condition(lambda: self.prompts.asking))(self._on_paste)
        for keys, handler, condition in self._confirm_bindings():
            kb.add(*keys, filter=condition, eager=True)(handler)
        asking = Condition(lambda: self.prompts.asking)
        for key in KEYS:   # every key an open question uses goes to it (Ctrl+C still interrupts)
            kb.add(key, filter=asking, eager=key != "<any>")(self._on_modal_key)
        styles = {**chrome.prompt_styles(self.view.skin), **self.view.prompt_style()}
        return Application(layout=Layout(self._layout(), focused_element=self.input), key_bindings=kb,
                           style=Style.from_dict(styles), full_screen=False,
                           mouse_support=False, erase_when_done=True)

    def _layout(self) -> Container:
        self.input = TextArea(multiline=True, wrap_lines=True, prompt=self._prompt, dont_extend_height=True,
                              history=FileHistory(str(self.conversation.home.path / ".hermes_history")),
                              completer=SlashCompleter(self.strings, self._skill_rows), complete_while_typing=True,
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
        # After a longer prefix list, give the unused rows back to the transcript.
        if isinstance(menu.content, Window):
            menu.content.dont_extend_height = Always()
        shown, asking = Condition(lambda: self.prompts.shown), Condition(lambda: self.prompts.asking)
        panel = ConditionalContainer(Window(FormattedTextControl(self._panel), wrap_lines=True), filter=shown)
        hint = ConditionalContainer(Window(FormattedTextControl(self.prompts.hint), height=1), filter=shown)
        self.answer_box = Window(FormattedTextControl(self.prompts.composer, focusable=True, show_cursor=True),
                                 height=1, dont_extend_height=True)
        composer = [ConditionalContainer(self.input, filter=~asking),
                    ConditionalContainer(self.answer_box, filter=asking)]
        voice = ConditionalContainer(Window(FormattedTextControl(self.speech.hint), height=1, wrap_lines=False),
                                     filter=Condition(lambda: self.speech.visible) & ~shown)
        if self.view.classic:
            top = Window(char="─", height=1, style=rule)
            return HSplit([panel, hint, dock, status, voice, top, *composer, bottom, menu])
        return HSplit([panel, hint, dock, voice, top, *composer, bottom, menu, status])

    def _bindings(self) -> list[tuple[tuple[str, ...], Callable[[KeyPressEvent], None], FilterOrBool]]:
        """The key table: Enter sends, Alt+Enter and Ctrl+J add a line, Tab queues while a turn runs,
        Up/Down browse history, Ctrl+C stops or clears, Ctrl+D leaves on an empty composer, Esc Esc
        drops the draft, Ctrl+L repaints."""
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
            (self.speech.keys, self._on_record, Condition(lambda: self.speech.enabled)),
        ]

    def _confirm_bindings(self) -> list[tuple[tuple[str, ...], Callable[[KeyPressEvent], None], FilterOrBool]]:
        """While a destructive command asks: ↑/↓ move, 1-3 answer at once, Enter answers with what
        was typed or the highlighted row, Esc cancels (Ctrl+C too, in `_on_ctrl_c`)."""
        confirming = Condition(lambda: self.prompts.confirming is not None)

        def number(index: int) -> Callable[[KeyPressEvent], None]:
            return lambda event: self._close_confirm(event, self.prompts.choose(index=index))

        def counted(index: int) -> Condition:
            return Condition(lambda: self.prompts.confirming is not None
                             and index < len(self.prompts.confirming.confirm.choices))

        return [
            (("up",), lambda event: self.prompts.move(-1), confirming),
            (("down",), lambda event: self.prompts.move(1), confirming),
            (("enter",), lambda event: self._close_confirm(event, self.prompts.choose(event.current_buffer.text)),
             confirming),
            (("escape",), lambda event: self._close_confirm(event, self.prompts.cancel()), confirming),
            *(((str(n + 1),), number(n), counted(n)) for n in range(9)),
        ]

    # -- chrome ---------------------------------------------------------------------------------

    def _prompt(self) -> StyleAndTextTuples:
        if self.prompts.confirming is not None:
            return _formatted(self.prompts.mark(self.view.glyph()))
        return _formatted(self.view.prompt_fragments(busy=bool(self.host and self.host.busy)))

    def _panel(self) -> StyleAndTextTuples:
        size = self.app.output.get_size() if self.app else None
        return self.prompts.panel(size.columns if size else 80, size.rows if size else 24)

    def _placeholder(self) -> str:
        if self.prompts.confirming is not None:
            return self.prompts.placeholder()
        busy = bool(self.host and self.host.busy)
        return chrome.placeholder(busy, self.settings.busy_input_mode, self.example, self.strings, self.view.classic)

    def _width(self) -> int:
        return self.app.output.get_size().columns if self.app else 80

    def _snapshot(self) -> chrome.Snapshot:
        host, meter, now = self.host, self._meter, self._clock()
        busy = bool(host and host.busy)
        title = self.settings.get("pending_title") or self.view.session_title(self.conversation.home, self.session_id)
        model = host.session.route.model if host else self.conversation.model
        latency = sum(meter.latencies) / len(meter.latencies) if meter.latencies else None
        velocity = sum(meter.outputs) / sum(meter.latencies) if meter.latencies and sum(meter.latencies) else None
        prompt = now - meter.prompt_started if busy and meter.prompt_started is not None else meter.prompt_seconds
        return chrome.Snapshot(
            width=self._width(), model=model, busy=busy, cache_hit=meter.cache_hit(),
            busy_mode=self.settings.busy_input_mode, session_seconds=self.conversation.elapsed(),
            prompt_seconds=prompt, idle_seconds=None if busy or meter.answered_at is None else now - meter.answered_at,
            context_tokens=meter.context, context_length=self._context_length(), estimated=meter.estimated,
            latency=latency, velocity=velocity, cwd=str(Path.cwd()), title=title or "",
            activity=self.strings("cli.modern.working"), classic=self.view.classic, prompting=self.prompts.shown)

    def _context_length(self) -> int:
        """The conversation's window as its compaction counts it: `model.context_length`, else the
        route's own (the model tables, a window the endpoint stated), as `main`'s gauge shows it.
        Looked up again when the route changes (`/model`, a fallback)."""
        route = self.host.session.route if self.host is not None else None
        key = (route.model, route.provider, route.endpoint.url) if route is not None else None
        if self._window is None or self._window[0] != key:
            from hermes.agent import CompactionPolicy
            from hermes.core.config.store import Config

            window = None if route is None else context_window(
                route.model, route.provider, route.quirks.context_window, base_url=route.endpoint.url,
                cache=cached_windows(self.conversation.home.path))
            policy = CompactionPolicy.from_config(Config(dict(self.conversation.config)), window)
            self._window = key, policy.context_length
        return self._window[1]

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

    def _on_record(self, event: KeyPressEvent) -> None:
        self.speech.record(busy=bool(self.host and self.host.busy))
        event.app.invalidate()

    def _on_ctrl_c(self, event: KeyPressEvent) -> None:
        """Ctrl+C closes a confirmation; else it withdraws an open question (cancelled) and stops
        its turn; else it stops the turn, clears the draft, or leaves."""
        if self.prompts.confirming is not None:
            self._close_confirm(event, self.prompts.cancel())
            return
        host = self.host
        if self.prompts.asking and host is not None:   # main closes the question, then stops the turn quietly
            event.app.current_buffer.reset()
            for line in self.prompts.modals.withdraw():
                self.view.write(self.view.prompt_line(line))
            self._turn.stopped_in_tool = True
            host.interrupt()
            self._sync_focus()
            return
        if self.speech.interrupt():
            event.app.invalidate()
            return
        now = self._clock()
        if host is not None and host.busy and not event.current_buffer.text:
            if now - self._last_ctrl_c < _FORCE_EXIT_WINDOW:
                self.view.write(self.view.force_exiting())
                self.exit_code = 130
                event.app.exit(result=130)
                return
            self._last_ctrl_c = now
            self.view.write(self.view.interrupting(again=True))
            self._turn.stopped_in_tool = bool(self._turn.calls)
            host.interrupt()
            return
        if event.current_buffer.text:
            event.current_buffer.reset()
            return
        event.app.exit(result=0)

    def _on_modal_key(self, event: KeyPressEvent) -> None:
        """A key for the question on screen; the summary lines it leaves are printed."""
        for line in self.prompts.modals.key(event.key_sequence[0].key, event.data):
            self.view.write(self.view.prompt_line(line))
        self._sync_focus()

    def _close_confirm(self, event: KeyPressEvent, chosen: tuple[Confirm, str | None] | None) -> None:
        event.current_buffer.reset()
        if chosen is not None:
            self._answer_confirm(*chosen)
        self._invalidate()

    def _sync_focus(self) -> None:
        """The answer row has the keyboard while a question is on screen, the composer otherwise."""
        app = self.app
        if app is None:
            return
        target = self.answer_box if self.prompts.asking else self.input.window
        if app.layout.current_window is not target:
            app.layout.focus(target)
        app.invalidate()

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
        if text.lstrip().startswith("/") and not text.lstrip().startswith("//"):
            self._slash(text.strip())
            return
        if stopped := self.speech.stop_phrase(text, typed=True):
            self.view.write(self.view.reply(stopped))
            return
        if host.busy:
            self._busy_input(text, BusyInput.parse(self.settings.busy_input_mode))
            return
        self._submit(text)

    def _busy_input(self, text: str, mode: BusyInput) -> None:
        host = self.host
        assert host is not None
        self.speech.interrupt()
        disposition = host.busy_input(expand(text), mode)
        if disposition is Disposition.INTERRUPTED:
            self._turn.redirected.append(expand(text))
        self.view.write(self.view.busy_disposition(disposition, text))
        if self.settings.take_busy_tip():
            self.view.write(self.view.busy_tip(disposition))
        self._invalidate()

    def _submit(self, text: str, *, images: tuple[Path, ...] = (), spoken: bool = False) -> None:
        host = self._ready(wait=True)
        if host is None:
            return
        if not spoken:
            self.speech.interrupt()
        full = text if spoken or isinstance(text, SkillLine) else expand(text)
        if not isinstance(text, SkillLine):  # skill commands were already echoed by _slash
            self.view.write(self.view.user_echo(full))
        self._gap = not self.view.classic
        now = self._clock()
        self._turn = _Turn(started=now, asked=now, text=full, spoken=spoken)
        self._meter.prompt_started = now
        if spoken:
            host.submit(full, instructions="Voice input. Respond conversationally in two or three short sentences. "
                        "Avoid code blocks and Markdown.")
            self.speech.submitted()
        else:
            host.submit(full, images=images)
        self._invalidate()

    def _skill_rows(self) -> list[tuple[str, str]]:
        if self.host is None or self.launch.options.ignore_user_config:
            return []
        from hermes.cli.repl.slash_host import SlashHost
        from hermes.slash.skills import bundle_commands, skill_commands

        host = SlashHost(self)
        descriptions = {key: skill.description for key, skill in skill_commands(host).items()}
        descriptions.update({key: b.description for key, b in bundle_commands(host.home.path, host.environ).items()})
        return sorted((key[1:], description) for key, description in descriptions.items())

    def _slash(self, line: str) -> None:
        from hermes.cli.repl.slash_host import SlashHost
        from hermes.cli.slash import TABLE
        from hermes.slash import dispatch

        if not (self.host and self.host.busy):  # a command typed while a turn runs is not echoed
            self.view.write(self.view.slash_echo(line))
        reply = dispatch(line, SlashHost(self), TABLE, counted=self._count_command)
        if reply.lines:  # before the effect: `/retry` says "Retrying" before its message is sent again, as main
            self.view.write(self.view.reply(reply))
        self._apply(reply)

    def _count_command(self, name: str) -> None:
        if (metrics := self.conversation.metrics) is not None:
            metrics.slash_command(name, "cli")

    def _apply(self, reply: Reply) -> None:
        host = self.host
        assert host is not None
        effect = reply.effect
        if effect is Effect.EXIT:
            self.delete_on_exit = reply.payload == "delete"
            if self.app is not None:
                self.app.exit(result=0)
        elif effect is Effect.SKILL:
            from hermes.core.config.store import Unreadable
            from hermes.core.profiles.ownership import RunsElsewhere
            from hermes.slash.skills import skill_revision

            prompt = expand(reply.payload)
            try:
                line = SkillLine(prompt, skill_revision(prompt, host.session.skill_context()))
            except (OSError, ValueError, Unreadable, RunsElsewhere) as error:
                self.view.write(self.view.reply(Reply.say(str(error))))
                return
            self._submit(line) if not host.busy else host.pending.append(line)
        elif effect in (Effect.SUBMIT, Effect.QUEUE):  # a queued prompt goes at once when nothing runs
            self._submit(reply.payload) if not host.busy else host.pending.append(reply.payload)
        elif effect is Effect.CONFIRM and reply.confirm is not None:
            self.prompts.confirm(reply.confirm)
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

    def _answer_confirm(self, confirm: Confirm, raw: str | None) -> None:
        from hermes.cli.repl.slash_host import SlashHost
        from hermes.cli.slash import TABLE
        from hermes.slash import answer

        reply = answer(confirm, raw, SlashHost(self), TABLE)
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
        host.session.end("resumed_other")
        self.speech.interrupt()
        host.session.close()
        self.conversation.target = Resolved(Target.FOUND, session_id)
        self.host = Host(self.conversation.open(ask=_on_screen), clock=self._clock)
        self.session_id = self.host.session.id
        self._meter = self._fresh_meter()
        entries, skipped = self.view.recap_entries(self.host.session.transcript.messages,
                                                    self.conversation.config)
        if entries:   # the reply said which session it is; main recaps it under that line
            self.view.write(self.view.recap(entries, skipped))

    def _new_session(self, title: str, *, clear: bool) -> None:
        """Start over (`/new`, `/clear`); the reply already said so, and *title* waits as the pending
        title until the new conversation's first message."""
        from hermes.cli.repl.launch import Resolved, Target

        host = self.host
        assert host is not None
        if host.busy:
            host.interrupt()
        host.session.end("new_session")
        self.speech.interrupt()
        host.session.close()
        self.conversation.target = Resolved(Target.NEW)
        self.conversation.record_cwd = False
        self.conversation.restart_clock()
        self._meter = self._fresh_meter()
        self._open_behind()
        if clear and self.app is not None:
            self.app.renderer.clear()

    def _fresh_meter(self) -> _Meter:
        """The status line for a conversation switched to: main counts its context from zero (not
        unknown) and keeps the clocks of the last answer."""
        return _Meter(context=0, prompt_seconds=self._meter.prompt_seconds, answered_at=self._meter.answered_at)

    def _open_behind(self) -> None:
        """Open a new conversation on the opener thread, as at start-up: the screen answers at once
        and the next message waits for the session (`_ready`)."""
        self.host, self._opened, self._open_error = None, None, ""
        self.session_id = new_session_id()
        self._opener = threading.Thread(target=self._open, name="hermes-open", daemon=True)
        self._opener.start()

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
            changed = self._tick_prompts() or changed
            changed = self._tick_voice() or changed
            spinning = self._spinning()
            if changed or spinning or self.prompts.repaint_due():   # a shown prompt counts its seconds down
                self._invalidate()
            await asyncio.sleep(_PUMP_INTERVAL if spinning or changed else 0.2)

    def _tick_voice(self) -> bool:
        host = self.host
        blocked = not host or bool(host.pending) or self.prompts.shown
        update = self.speech.poll(ready=bool(host and not host.busy and not blocked), blocked=blocked)
        if update is None:
            return False
        if update.reply.lines:
            self.view.write(self.view.reply(update.reply))
        if update.interrupt and host and host.busy:
            host.interrupt()
        elif update.wake:
            if self.speech.wake.start_new_session:
                self._new_session("", clear=False)
            self.speech.wake_capture()
        elif update.submit:
            self._submit(update.submit, spoken=True)
        elif update.draft:
            buffer = self.input.buffer
            buffer.insert_text((" " if buffer.document.char_before_cursor.strip() else "") + update.draft)
        return True

    def _tick_prompts(self) -> bool:
        """Time out the question or confirmation on screen once its deadline passes."""
        lines = self.prompts.tick()
        for line in lines:
            self.view.write(self.view.prompt_line(line))
        if lines:
            self._sync_focus()
        if (confirm := self.prompts.expired()) is not None:
            self._answer_confirm(confirm, None)
            return True
        return bool(lines)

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
        from hermes.agent import (
            MemoryUnavailable,
            QuestionClosed,
            QuestionOpened,
            RowStored,
            TextDelta,
            ToolFinished,
            ToolProgress,
            ToolStarted,
            TurnEnded,
            UsageReported,
        )

        turn = self._turn
        if isinstance(event, MemoryUnavailable):   # the provider notice, once, before the turn's own output
            self.view.write(self.view.prompt_line(event.notice))
        elif isinstance(event, QuestionOpened | QuestionClosed):
            if isinstance(event, QuestionOpened):
                self._close_answer()
            for line in self.prompts.on_event(event):
                self.view.write(self.view.prompt_line(line))
            self._sync_focus()
        elif isinstance(event, TextDelta):
            self._stream_text(event.text)
        elif isinstance(event, ToolStarted):
            self._close_answer()
            turn.calls[event.call.id] = self._clock()
        elif isinstance(event, ToolProgress):
            self.view.write(self.view.prompt_line("\n" + event.text))
        elif isinstance(event, ToolFinished):
            self._tool_finished(event)
        elif isinstance(event, UsageReported):
            self._usage(event)
        elif isinstance(event, RowStored):
            if not turn.titled and self.host is not None:   # the conversation's row exists now
                turn.titled = True
                if not event.withheld:
                    self.titler.started(self.host.session.id, turn.text)
        elif isinstance(event, TurnEnded):
            self.prompts.on_event(event)
            self._sync_focus()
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
        meter.context, meter.estimated = usage.prompt_tokens, False   # the turn's own count, until it ends
        meter.prompt = usage.prompt_tokens
        meter.count(self.host.session.route.model if self.host else self.conversation.model, usage.prompt_tokens,
                    usage.cache_read_tokens)

    def _turn_ended(self, event: TurnEnded) -> None:
        from hermes.agent import EndReason

        turn, meter, result = self._turn, self._meter, event.result
        if result.reason in (EndReason.ANSWER, EndReason.BUDGET) and turn.stream is None and result.text:
            self._stream_text(result.text + "\n")
        self._close_answer()
        if result.reason is EndReason.INTERRUPTED and not turn.calls and not turn.stopped_in_tool:
            self.view.write((result.notice or self.view.interrupted_call()) + "\n")
            self._gap = False
        elif result.reason not in (EndReason.ANSWER, EndReason.INTERRUPTED) and result.error:
            self.view.write(self.view.error_line(result.error))
            if self.host and self.host.unsent_skill and not self.input.buffer.text:
                self._apply(Reply(effect=Effect.DRAFT, payload=self.host.unsent_skill))
        now = self._clock()
        if summary := turn.tally.summary(now - turn.started):
            self._print(self.view.turn_footer(summary), pay_gap=True)
        if event.context is not None:
            meter.context, meter.estimated = event.context.tokens, event.context.estimated
        elif meter.context is None:
            meter.context = 0
        meter.prompt_seconds = now - (meter.prompt_started or turn.started)
        meter.answered_at = now
        self._store_pending_title()
        if result.reason is EndReason.ANSWER and self.host is not None and turn.text and not result.withheld:
            self.titler.answered(self.host.session, turn.text)
            if not self.host.pending:
                self.speech.answered(result.text, spoken=turn.spoken)
        elif not self.speech.interjecting:
            self.speech.interrupt()

    def _store_pending_title(self) -> None:
        """A title named before the first message (`/title`) is stored once the conversation has a row."""
        title = self.settings.get("pending_title")
        if not title or self.host is None:
            return
        stored, refused = self.titler.rename(self.host.session.id, str(title))
        if stored or refused:
            self.settings.set("pending_title", None)
        if refused:
            self.view.write(self.view.error_line(refused))

    def _titled(self, session_id: SessionId) -> None:
        """A title was stored (any thread): show it on the next repaint."""
        self.view.forget_title(session_id)
        self._invalidate()

    def _invalidate(self) -> None:
        if self.app is not None:
            self.app.invalidate()


def _on_screen(question: OpenQuestion) -> None:
    """The REPL's `ask`: the question reaches the screen as the `QuestionOpened` event the turn's
    sink already carries, and the user's keys answer it there, so nothing is done here."""


def _ended(event: Event) -> bool:
    from hermes.agent import TurnEnded

    return isinstance(event, TurnEnded)


def _formatted(fragments: list[tuple[str, str]]) -> StyleAndTextTuples:
    """(style, text) pairs as prompt_toolkit's fragment list type."""
    return list(fragments)


def _failed(name: str, content: str) -> bool:
    return failure(name, content, False, lambda key, **_: key) is not None


def run(conversation: Conversation, launch: Launch) -> int:
    return Repl(conversation, launch).run()


__all__ = ["Repl", "run"]
