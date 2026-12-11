"""The question modals as the chat drives them: a prompt_toolkit application built the way the REPL
wires `Modals` (the panel, the hint row, the composer row, the modal key table), keys typed into a
pipe, the screen read back through a terminal emulator, and the answer that reaches the question.

The question objects are frozen dataclasses with the fields of `hermes.tools.questions.types`'s types and an
object with `OpenQuestion`'s `id` / `question` / `answer`: this branch does not have the agent's
question channel yet, and `Modals` reads questions by shape. `test_agent_reply_builds_the_agents_types`
checks the step from an answer to the agent's own reply types once that channel is present.
"""

# ruff: noqa: RUF001 -- the screens hold the prompt glyph and the row cursor (U+276F)
from __future__ import annotations

import asyncio
import importlib.util
import io
from collections.abc import Callable
from dataclasses import dataclass, field

import pyte
import pytest
from prompt_toolkit.application import Application
from prompt_toolkit.data_structures import Size
from prompt_toolkit.filters import Condition
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.key_binding import KeyBindings, KeyPressEvent
from prompt_toolkit.layout import HSplit, Layout, Window
from prompt_toolkit.layout.controls import FormattedTextControl
from prompt_toolkit.output.vt100 import Vt100_Output
from prompt_toolkit.styles import Style

from hermes.cli.repl import modals
from hermes.cli.repl.display.skins import load
from hermes.core.i18n import Strings

COLUMNS, ROWS = 80, 30
DOWN, TAB, BACKTAB, ENTER, ESC, BACKSPACE = "\x1b[B", "\t", "\x1b[Z", "\r", "\x1b", "\x7f"
SNAP = object()


@dataclass(frozen=True)
class Approval:
    title: str
    detail: str
    choices: tuple[str, ...] = ("once", "session", "always", "deny")


@dataclass(frozen=True)
class ClarifyQuestion:
    id: str
    question: str
    choices: tuple[str, ...] = ()
    multi_select: bool = False


@dataclass(frozen=True)
class Clarify:
    questions: tuple[ClarifyQuestion, ...]


@dataclass(frozen=True)
class Secret:
    name: str
    description: str


@dataclass
class Asked:
    question: object
    id: str = "sess:q1"
    replies: list[object] = field(default_factory=list)

    def answer(self, reply: object) -> bool:
        self.replies.append(reply)
        return len(self.replies) == 1


@dataclass
class Run:
    screens: list[list[str]]
    lines: list[str]
    asked: Asked


def screen_of(raw: str) -> list[str]:
    term = pyte.Screen(COLUMNS, ROWS)
    pyte.Stream(term).feed(raw)
    return [row.rstrip() for row in term.display]


def drive(question: object, steps: list[object], *, clock: Callable[[], float] = lambda: 0.0) -> Run:
    """Open *question* in an application wired as the REPL wires it and play *steps* (text sent to
    the input pipe, or `SNAP` to read the screen); the run ends when the question is answered."""
    skin = load("default")
    desk = modals.Modals(Strings(), skin, reply=lambda finished: finished, clock=clock)
    asked, lines, screens = Asked(question), [], []
    desk.opened(asked)
    out = io.StringIO()
    output = Vt100_Output(out, lambda: Size(rows=ROWS, columns=COLUMNS), term="xterm-256color", enable_cpr=False)

    def on_key(event: KeyPressEvent) -> None:
        press = event.key_sequence[0]
        lines.extend(desk.key(press.key, event.data))
        if not desk.open:
            event.app.exit()

    kb = KeyBindings()
    asking = Condition(lambda: desk.open)
    for key in modals.KEYS:
        kb.add(key, filter=asking, eager=key != "<any>")(on_key)
    composer = Window(FormattedTextControl(desk.composer, focusable=True, show_cursor=True), height=1)
    body = HSplit([Window(FormattedTextControl(lambda: desk.panel(COLUMNS, ROWS))),
                   Window(FormattedTextControl(desk.hint), height=1), composer])

    async def play() -> None:
        with create_pipe_input() as pipe:
            app: Application[None] = Application(
                layout=Layout(body, focused_element=composer), key_bindings=kb, input=pipe, output=output,
                style=Style.from_dict(modals.style(skin)), full_screen=False)

            async def pump() -> None:
                while desk.open:
                    lines.extend(desk.tick())
                    app.invalidate()
                    await asyncio.sleep(0.05)
                app.exit()

            def start() -> None:
                app.create_background_task(pump())

            task = asyncio.ensure_future(app.run_async(pre_run=start))
            for step in steps:
                await asyncio.sleep(0.15)
                if step is SNAP:
                    screens.append(screen_of(out.getvalue()))
                elif callable(step):
                    step()
                else:
                    pipe.send_text(str(step))
            await asyncio.wait_for(task, 10)

    asyncio.run(play())
    return Run(screens, lines, asked)


def test_approval_shows_mains_panel_and_answers_the_highlighted_choice() -> None:
    run = drive(Approval("delete in root path", "rm -rf /tmp/x"), [SNAP, DOWN, SNAP, ENTER])
    first, moved = run.screens
    assert "│ rm -rf /tmp/x                                  │" in first
    assert "│ ❯ 1. Allow once                                │" in first
    assert "│   2. Allow for this session                    │" in first
    assert "│   3. Add to permanent allowlist                │" in first
    assert "│   4. Deny                                      │" in first
    assert "│ delete in root path                            │" in first
    assert "  ↑/↓ to select, Enter to confirm  (300s)" in first
    assert "⚠ ❯" in first
    assert "│ ❯ 2. Allow for this session                    │" in moved
    assert run.asked.replies == [modals.Decided("session")]
    assert run.lines == ["\n⚠ Approval: rm -rf /tmp/x → allowed for session"]


def test_a_long_command_offers_the_full_view_and_a_number_key_decides() -> None:
    command = "rm -rf " + " ".join(f"/tmp/dir{n}" for n in range(40))
    run = drive(Approval("recursive delete", command), [SNAP, "5", SNAP, "4"])
    short, full = run.screens
    assert any("… (choose Show full command)" in row for row in short)
    assert any("5. Show full command" in row for row in short)
    assert any("/tmp/dir39" in row for row in full) and not any("Show full command" in row for row in full)
    assert run.asked.replies == [modals.Decided("deny")]


QUESTIONS = Clarify((
    ClarifyQuestion("q0", "Which database should we use?", ("SQLite (Recommended)", "Postgres", "MySQL")),
    ClarifyQuestion("q1", "Which colors?", ("Red (Recommended)", "Green", "Blue"), multi_select=True),
    ClarifyQuestion("q2", "Anything else to know?"),
))


def test_clarify_batch_locks_choices_other_multi_select_and_a_skip() -> None:
    steps = [SNAP, DOWN, DOWN, DOWN, ENTER, "Oracle", SNAP, ENTER, SNAP,
             " ", DOWN, DOWN, " ", DOWN, " ", ENTER, "Teal", ENTER, SNAP, ENTER]
    run = drive(QUESTIONS, steps)
    opened, typed, second, third = run.screens
    assert "╭─ Hermes Agent needs your input ────────────────╮" in opened
    assert "│ 3 questions                                    │" in opened
    assert "│ ▸ Which database should we use?                │" in opened
    assert "│   ❯ 1. SQLite (Recommended)                    │" in opened
    assert "│     4. Other (type your answer)                │" in opened
    assert "│ · Which colors?                                │" in opened
    assert "  ↑/↓ to select, Enter to lock, Tab next question  (90s)" in opened
    assert "│   ❯ 4. Other (type below)                      │" in typed
    assert "✎ ❯ Oracle" in typed
    assert "│ ✓ Which database should we use?                │" in second
    assert "│     Oracle                                     │" in second
    assert "│   ❯ [ ] 1. Red (Recommended)                   │" in second
    assert any("│     [\"Red (Recommended)\", \"Blue\", \"Teal\"]" in row for row in third)
    assert any("Type your answer in the prompt below, then press Enter." in row for row in third)
    assert run.asked.replies == [modals.Answered(
        {"q0": "Oracle", "q1": ("Red (Recommended)", "Blue", "Teal"), "q2": None})]
    assert run.lines == ["\n? Clarify: Which database should we use? → Oracle",
                         "\n? Clarify: Which colors? → [\"Red (Recommended)\", \"Blue\", \"Teal\"]",
                         "\n? Clarify: Anything else to know? → "]


def test_clarify_tab_walks_the_batch_and_revisiting_restores_the_answer() -> None:
    steps = [TAB, "1", "3", ENTER, ENTER, TAB, SNAP, BACKTAB, "2"]
    run = drive(QUESTIONS, steps)
    (revisit,) = run.screens
    assert "│ ✓ Which colors?                                │" in revisit
    assert "│     [\"Red (Recommended)\", \"Blue\"]              │" in revisit
    assert "│   ❯ [x] 1. Red (Recommended)                   │" in revisit
    assert "│     [x] 3. Blue                                │" in revisit
    assert run.asked.replies == [modals.Answered({"q1": ("Red (Recommended)", "Blue"), "q2": None,
                                                   "q0": "Postgres"})]


def test_secret_is_masked_and_escape_declines() -> None:
    question = Secret("DEMO_API_KEY", "Enter your Demo API key\nGet one at https://example.com/keys")
    kept = drive(question, [SNAP, "abc1234", BACKSPACE, SNAP, ENTER])
    empty, typed = kept.screens
    assert "╭─ 🔑 Skill Setup Required ──────────────────────────────╮" in empty
    assert "│ Enter your Demo API key                                │" in empty
    assert "│ Get one at https://example.com/keys                    │" in empty
    assert "│ Enter secret below (hidden), ESC or Ctrl+C to skip     │" in empty
    assert "🔑 ❯ type secret (hidden), Enter to submit · ESC to skip" in empty
    assert "🔑 ❯ ******" in typed and not any("abc" in row for row in typed)
    assert kept.asked.replies == [modals.Revealed("abc123")]
    assert kept.lines == []
    declined = drive(question, ["abc", ESC])
    assert declined.asked.replies == [modals.Revealed(None)]
    assert declined.lines == ["  ⏭ Secret entry skipped"]


def test_a_shown_question_times_out_at_its_deadline() -> None:
    now = [0.0]
    run = drive(Approval("delete in root path", "rm -rf /tmp/x"),
                [SNAP, lambda: now.__setitem__(0, 299.5), SNAP, lambda: now.__setitem__(0, 301.0)],
                clock=lambda: now[0])
    assert "  ↑/↓ to select, Enter to confirm  (300s)" in run.screens[0]
    assert run.asked.replies == [modals.Unanswered("timed_out", "the user did not answer within 300s")]
    assert run.lines == ["  ⏱ Timeout — denying command", "\n⚠ Approval: rm -rf /tmp/x → timed out (no response)"]


def test_an_interrupt_closes_the_shown_question_and_opens_the_next() -> None:
    desk = modals.Modals(Strings(), load("default"), reply=lambda finished: finished)
    first, second = Asked(Approval("why", "rm -rf /tmp/x"), "s:q1"), Asked(Secret("TOKEN", ""), "s:q2")
    desk.opened(first)
    desk.opened(second)
    assert desk.closed("s:q1", "cancelled") == ["\n⚠ Approval: rm -rf /tmp/x → denied"]
    assert isinstance(desk.current, modals.SecretState)
    assert desk.closed("s:q9", "cancelled") == []
    assert desk.closed("s:q2", "cancelled") == ["  ⏭ Secret entry skipped"]
    assert not desk.open and first.replies == [] and second.replies == []


def test_agent_reply_builds_the_agents_types() -> None:
    if importlib.util.find_spec("hermes.tools.questions.types") is None:
        pytest.skip("the agent's question channel (rw/agent) is not on this branch yet")
    ask = importlib.import_module("hermes.tools.questions.types")
    assert modals.agent_reply(modals.Decided("once")) == ask.ApprovalReply("once")
    assert modals.agent_reply(modals.Answered({"q0": None})) == ask.ClarifyReply({"q0": None})
    assert modals.agent_reply(modals.Revealed(None)) == ask.SecretReply(None)
    assert modals.agent_reply(modals.Unanswered("timed_out", "late")) == ask.NoReply(ask.Outcome.TIMED_OUT, "late")
