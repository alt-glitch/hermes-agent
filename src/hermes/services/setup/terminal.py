"""The terminal driver: draws each `Step` with `main`'s screens and turns keys into `Answer`s.

Menus (`Choice`, `YesNo`, `Checklist`) are curses full-screen lists on the alternate screen; Esc and
Ctrl+C there cancel, Left goes back where the step allows it. Text is a line prompt; a `Secret` echoes
`*` per character as `main`'s masked prompt does; Ctrl+C or end of input at either is `Skip`. A `SignIn`
runs the model layer's sign-in on this console.
"""

import codecs
import os
import re
import sys
from collections.abc import Callable
from typing import assert_never

from hermes.core.secret import Secret
from hermes.services.setup.flow import Wizard
from hermes.services.setup.menu import BACK, Nav
from hermes.services.setup.menu import Choice as Menu
from hermes.services.setup.steps import (
    Ack,
    Answer,
    Back,
    Cancel,
    Checked,
    Checklist,
    Choice,
    Confirmed,
    Done,
    Keyed,
    Line,
    Masked,
    Note,
    Picked,
    SignIn,
    SignInFailed,
    Skip,
    Step,
    Text,
    Tone,
    Typed,
    YesNo,
)

_PASTE = re.compile(r"\x1b\[\s*200~|\x1b\[\s*201~")
_COLORS = {
    Tone.HEADER: "\x1b[36m\x1b[1m",
    Tone.INFO: "\x1b[2m",
    Tone.SUCCESS: "\x1b[32m",
    Tone.WARNING: "\x1b[33m",
    Tone.ERROR: "\x1b[31m",
    Tone.BANNER: "\x1b[35m",
}


def run(wizard: Wizard, sign_in: Callable[[SignIn], Answer] | None = None, *,
        write: Callable[[str], object] = sys.stdout.write) -> Done:
    """Drive *wizard* to its end on this terminal; *sign_in* runs a `SignIn` step on it (it prints the
    sign-in's own lines and answers `SignedIn` or `SignInFailed`)."""
    step = wizard.now
    while isinstance(step, Step):
        show(step.said, write)
        if isinstance(step.ask, SignIn) and sign_in is not None:
            step = wizard.answer(sign_in(step.ask))
            continue
        step = wizard.answer(answer(step))
    show(step.said, write)
    return step


def show(lines: tuple[Line, ...], write: Callable[[str], object] = sys.stdout.write) -> None:
    colour = sys.stdout.isatty() and "NO_COLOR" not in os.environ
    for line in lines:
        code = _COLORS.get(line.tone, "") if colour and line.text else ""
        write(f"{code}{line.text}\x1b[0m\n" if code else f"{line.text}\n")
    sys.stdout.flush()


def answer(step: Step) -> Answer:
    ask = step.ask
    match ask:
        case Choice():
            menu = Menu(ask.title, ask.options, ask.default, searchable=ask.searchable, back=step.back,
                        description=ask.description)
            return _nav(menu.pick(), lambda index: Picked(index))
        case YesNo():
            menu = Menu(ask.question, ("Yes", "No"), 0 if ask.default else 1, back=step.back,
                        description=ask.description)
            return _nav(menu.pick(), lambda index: Confirmed(index == 0))
        case Checklist():
            menu = Menu(ask.title, ask.items, 0, back=step.back, chosen=set(ask.selected),
                        searchable=step.key == "tools.checklist")
            outcome = menu.pick_many()
            return outcome_nav(outcome) if isinstance(outcome, Nav) else Checked(outcome)
        case Text():
            return _line(ask.label)
        case Masked():
            return _masked(ask.label)
        case Note():
            return Ack()
        case SignIn():
            return _sign_in(ask)
        case _:
            assert_never(ask)


def outcome_nav(outcome: Nav) -> Answer:
    return Back() if outcome is BACK else Cancel()


def _nav(outcome: int | Nav, make: Callable[[int], Answer]) -> Answer:
    return outcome_nav(outcome) if isinstance(outcome, Nav) else make(outcome)


def _line(label: str) -> Answer:
    try:
        raw = input(label)
    except EOFError, KeyboardInterrupt:
        print()
        return Skip()
    return Typed(_PASTE.sub("", raw).strip())


def _masked(label: str) -> Answer:
    """`main`'s masked prompt: a `*` per character typed, Backspace erases one, Enter ends."""
    if os.name == "nt" or not (sys.stdin.isatty() and sys.stdout.isatty()):
        import getpass

        try:
            return Keyed(Secret(getpass.getpass(label, echo_char="*").strip()))
        except EOFError, KeyboardInterrupt:
            print()
            return Skip()
    import termios
    import tty

    fd = sys.stdin.fileno()
    saved = termios.tcgetattr(fd)
    decode = codecs.getincrementaldecoder(sys.stdin.encoding or "utf-8")(errors="replace")
    typed: list[str] = []
    try:
        # setraw turns off echo and flushes pending input. Do both before
        # inviting a paste or it can be echoed and its prefix discarded.
        tty.setraw(fd)
        sys.stdout.write(label)
        sys.stdout.flush()
        while True:
            raw = os.read(fd, 1)
            if not raw:
                return Skip()
            ch = decode.decode(raw)
            if not ch:
                continue
            if ch in ("\r", "\n"):
                break
            if ch in ("\x03", "\x04") and (ch == "\x03" or not typed):
                termios.tcsetattr(fd, termios.TCSADRAIN, saved)
                sys.stdout.write("\n\n" if ch == "\x03" else "\n")  # main: the interrupt adds a blank line
                return Skip()
            if ch in ("\x7f", "\x08"):
                if typed:
                    typed.pop()
                    sys.stdout.write("\b \b")
            elif ch == "\x1b":
                _drain_sequence(fd)
            elif ch >= " ":
                typed.append(ch)
                sys.stdout.write("*")
            sys.stdout.flush()
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, saved)
    sys.stdout.write("\n")
    sys.stdout.flush()
    return Keyed(Secret(_PASTE.sub("", "".join(typed)).strip()))


def _drain_sequence(fd: int) -> None:
    """Drop the rest of an escape sequence (an arrow key) so it is not typed into the secret."""
    import select

    while select.select([fd], [], [], 0.02)[0]:
        if os.read(fd, 1) in (b"~", b"A", b"B", b"C", b"D", b"H", b"F"):
            return


def _sign_in(ask: SignIn) -> Answer:
    """A driver given no sign-in runner: the step fails with words that name the command."""
    return SignInFailed(ask.provider, (f"Sign in with `{ask.command}`.",))
