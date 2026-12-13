"""The engine that runs a setup flow one answer at a time.

A flow is a generator: it yields `Asking` (a question with its key) and is sent the `Answer`, so a
flow reads top to bottom with `yield from` for sub-flows, and the type checker sees every branch. What
a flow prints goes through `Ctx.say` and reaches the client with the next step. `Wizard` holds one
run: `now` is where it stands, `answer` moves it. Nothing here waits for a person, so the RPC server
can keep a `Wizard` between two calls and the terminal can drive it in a loop.

Left arrow (`Back`) follows `main`'s setup: inside `sections`, menus are counted per section; going back
re-runs the section and answers its earlier menus from what was chosen (text prompts are asked again,
lines are printed again), or, from a section's first menu, re-runs the previous section up to its last
menu. Esc (`Cancel`) at a menu ends the run with the run's cancel words; what was saved stays saved.
"""

from collections.abc import Callable, Generator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TypeVar

from hermes.core.metrics import DISCARD, Recorder
from hermes.services.setup.steps import (
    MENUS,
    Answer,
    Ask,
    Back,
    Cancel,
    Choice,
    Done,
    Line,
    Outcome,
    Skip,
    Step,
    Tone,
)

T = TypeVar("T")


@dataclass(frozen=True, slots=True)
class Asking:
    """What a flow yields: the question, its stable key, and whether Left may go back from it."""

    ask: Ask
    key: str
    back: bool = False


Flow = Generator[Asking, Answer, T]


class Cancelled(Exception):
    """Esc at a menu: the run stops here."""


class Interrupted(Exception):
    """Ctrl+C at a line prompt outside the places that take it as an empty answer: `main` exits 1."""


class GoBack(Exception):
    def __init__(self, menu: int) -> None:
        super().__init__(menu)
        self.menu = menu


@dataclass
class Ctx:
    """One run's world: the home, the launch environment, and the lines waiting for the next step."""

    home: Path
    environ: Mapping[str, str]
    pending: list[Line] = field(default_factory=list)
    metrics: Recorder = DISCARD   # where a finished run's `hermes.setup.completed` goes

    def say(self, text: str = "", tone: Tone = Tone.PLAIN) -> None:
        self.pending.append(Line(text, tone))

    def info(self, *lines: str | None) -> None:
        """`main`'s `_info`: each line through print_info; None is a bare blank line."""
        for line in lines:
            self.say() if line is None else self.say(f"  {line}", Tone.INFO)

    def header(self, title: str, *, gap: bool = False) -> None:
        if gap:
            self.say()
        self.say()
        self.say(f"◆ {title}", Tone.HEADER)

    def success(self, text: str) -> None:
        self.say(f"✓ {text}", Tone.SUCCESS)

    def warning(self, text: str) -> None:
        self.say(f"⚠ {text}", Tone.WARNING)

    def error(self, text: str) -> None:
        self.say(f"✗ {text}", Tone.ERROR)

    def take(self) -> tuple[Line, ...]:
        out, self.pending = tuple(self.pending), []
        return out


def ask(question: Ask, key: str) -> Flow[Answer]:
    """Ask once and return the raw answer (`Cancel` at a menu has already ended the run)."""
    answer = yield Asking(question, key)
    return answer


# -- sections with Left-arrow navigation ---------------------------------------------------------------


@dataclass
class _Nav:
    index: int = 0
    menu: int = 0
    resolved: list[Answer] = field(default_factory=list)
    replay: list[Answer] = field(default_factory=list)


def sections(ctx: Ctx, steps: Sequence[tuple[str, Callable[[], Flow[object]]]]) -> Flow[None]:
    """Run *steps* (label, flow) in order with `main`'s Left-arrow rules across and within them."""
    answers: dict[int, list[Answer]] = {}
    replays: dict[int, list[Answer]] = {}
    index = 0
    while index < len(steps):
        label, make = steps[index]
        nav = _Nav(index=index, replay=replays.pop(index, []))
        try:
            yield from _navigated(make(), nav)
        except GoBack as back:
            answers[index] = list(nav.resolved)
            if back.menu > 0:
                previous, target = index, back.menu - 1
            else:
                previous = max(0, index - 1)
                target = max(0, len(answers.get(previous, [])) - 1)
            replays[previous] = answers.get(previous, [])[:target]
            ctx.say()
            if previous == index:
                ctx.info(f"Returning to the previous choice in {label}...")
            else:
                ctx.info(f"Returning to {steps[previous][0]}...")
            index = previous
            continue
        answers[index] = list(nav.resolved)
        index += 1


def _navigated(inner: Flow[object], nav: _Nav) -> Flow[None]:
    """Pass *inner*'s questions out, counting menus: replay recorded answers, turn Left into `GoBack`."""
    try:
        asking = next(inner)
        while True:
            if isinstance(asking.ask, MENUS):
                menu = nav.menu
                nav.menu += 1
                if menu < len(nav.replay):
                    answer: Answer = nav.replay[menu]
                else:
                    answer = yield Asking(asking.ask, asking.key, back=nav.index > 0 or menu > 0)
                    if isinstance(answer, Back):
                        raise GoBack(menu)
                nav.resolved[menu:] = [answer]
            else:
                answer = yield asking
            asking = inner.send(answer)
    except StopIteration:
        return
    finally:
        inner.close()


# -- one run ------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Ending:
    """How a flow ends when it returns normally."""

    outcome: Outcome = Outcome.COMPLETED
    code: int = 0


class Wizard:
    """One run of a flow: `now` is the current `Step` or the `Done` it ended with."""

    def __init__(self, ctx: Ctx, flow: Flow[Ending], *, cancelled: Sequence[Line]) -> None:
        self._ctx, self._flow, self._cancelled = ctx, flow, tuple(cancelled)
        self._asking: Asking | None = None
        self.now: Step | Done = self._advance(None)

    def answer(self, answer: Answer) -> Step | Done:
        if isinstance(self.now, Done):
            return self.now
        asking = self._asking
        assert asking is not None
        if isinstance(answer, Back) and not asking.back:
            return self.now  # Left where there is nothing to go back to: the menu stays
        if isinstance(answer, Cancel) and isinstance(asking.ask, MENUS) and not _leavable(asking.ask):
            self._flow.close()
            self._ctx.pending.extend(self._cancelled)
            self.now = Done(Outcome.CANCELLED, self._ctx.take())
            return self.now
        self.now = self._advance(answer)
        return self.now

    def _advance(self, answer: Answer | None) -> Step | Done:
        ctx = self._ctx
        try:
            asking = next(self._flow) if answer is None else self._flow.send(answer)
        except StopIteration as stop:
            ending = stop.value if isinstance(stop.value, Ending) else Ending()
            return Done(ending.outcome, ctx.take(), ending.code)
        except Cancelled:
            ctx.pending.extend(self._cancelled)
            return Done(Outcome.CANCELLED, ctx.take())
        except Interrupted:
            ctx.say()
            return Done(Outcome.CANCELLED, ctx.take(), 1)
        self._asking = asking
        return Step(asking.key, asking.ask, ctx.take(), asking.back)


def _leavable(question: Ask) -> bool:
    match question:
        case Choice(leavable=True):
            return True
        case _:
            return False


def expect_skip(answer: Answer) -> bool:
    """True for the answers that mean "nothing typed" at a line prompt."""
    match answer:
        case Skip():
            return True
        case Cancel() | Back():
            return True
        case _:
            return False

