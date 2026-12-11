"""What the composer answers in place of a chat message: the questions a running turn's tools put
to the user (`modals.Modals`) and a destructive slash command's confirmation (`Confirming`).

`Prompts` holds both and renders what they show above the composer (the bordered panel, the hint
row with its countdown) and in it (the prompt mark, the placeholder). The agent's questions arrive
as `QuestionOpened` events and leave as `QuestionClosed`; the user's keys answer them through
`Modals.key`. A confirmation is the REPL's own: its answer goes back to `hermes.slash.answer`.
Call everything from the surface's thread.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from prompt_toolkit.formatted_text import StyleAndTextTuples as Fragments

    from hermes.cli.repl.modals import Finished, Modals
    from hermes.cli.repl.display.skins import Skin
    from hermes.core.i18n import Strings
    from hermes.slash import Confirm

CONFIRM_TIMEOUT = 120.0  # main's slash-confirm modal gives up after two minutes, as "no input"
CONFIRM_REPAINT = 5.0    # and repaints its countdown this often


@dataclass(frozen=True, slots=True)
class Confirming:
    """A destructive command's question on screen: the highlighted choice and when it gives up."""

    confirm: Confirm
    selected: int = 0
    deadline: float = 0.0


def confirm_panel(state: Confirming, strings: Strings, *, columns: int, rows: int) -> Fragments:
    """`main`'s confirmation panel: title, the detail, numbered choices with their notes, the keys."""
    from hermes.cli.repl import modals

    confirm = state.confirm
    title = confirm.title or strings("cli.tui.confirm_title")
    footer = strings("cli.tui.confirm_footer")
    labels = [f"{modals.CURSOR if i == state.selected else ' '} [{i + 1}] {choice.label} — {choice.detail}"
              for i, choice in enumerate(confirm.choices)]
    preview = [row for line in confirm.detail.splitlines() for row in modals.wrap(line, 72, keep_ws=True)]
    preview += [row for label in labels for row in modals.wrap(label, 72, "    ", keep_ws=True)]
    box = modals.Box("class:approval-border", modals.box_width(title, [*preview, footer], columns, low=56, high=86))
    inner = max(8, box.width - 2)
    detail = [row for line in confirm.detail.splitlines() for row in modals.wrap(line, inner, keep_ws=True)]
    choices = [(i, row) for i, label in enumerate(labels) for row in modals.wrap(label, inner, "    ", keep_ws=True)]
    most = min(8, max(1, max(0, rows - modals.RESERVED_BELOW) - 6 - len(choices)))
    if len(detail) > most:
        detail = [*detail[:max(1, most - 1)], strings("cli.tui.detail_truncated")]
    box.top().row("class:approval-title", title)
    box.blank()
    for row in detail:
        box.row("class:approval-desc", row)
    box.blank()
    for i, row in choices:
        box.row("class:approval-selected" if i == state.selected else "class:approval-choice", row)
    box.blank()
    box.row("class:approval-cmd", footer)
    return box.close()


class Prompts:
    """The open questions and the open confirmation; at most one of each kind is shown at a time,
    a confirmation first (it can only open while no question waits)."""

    def __init__(self, strings: Strings, skin: Skin, config: Mapping[str, Any], *,
                 clock: Callable[[], float] = time.monotonic, reply: Callable[[Finished], object] | None = None):
        self.strings = strings
        self.confirming: Confirming | None = None
        self._skin, self._config, self._reply = skin, config, reply
        self._modals: Modals | None = None
        self._clock = clock
        self._painted = clock()

    @property
    def modals(self) -> Modals:
        """The agent's questions; built with the first one (the chat's first frame never loads them)."""
        if self._modals is None:
            from hermes.cli.repl import modals

            display = self._config.get("display")
            persist = display.get("persist_prompts", True) if isinstance(display, Mapping) else True
            self._modals = modals.Modals(self.strings, self._skin, timeouts=modals.Timeouts.from_config(self._config),
                                         clock=self._clock, summaries=persist is not False,
                                         **({"reply": self._reply} if self._reply else {}))
        return self._modals

    @property
    def asking(self) -> bool:
        """An agent question is on screen: keys go to it, not to the composer."""
        return self._modals is not None and self._modals.open and self.confirming is None

    @property
    def shown(self) -> bool:
        return self.confirming is not None or (self._modals is not None and self._modals.open)

    def tick(self) -> list[str]:
        """Answer the shown question as timed out once its deadline passes; the lines to print."""
        return self._modals.tick() if self._modals is not None else []

    def composer(self) -> Fragments:
        return self._modals.composer() if self._modals is not None else []

    def on_event(self, event: object) -> list[str]:
        """Follow the agent's questions: `QuestionOpened` queues one for the screen, its
        `QuestionClosed` takes it off if the user had not answered it (the lines `main` leaves in the
        scrollback then), `TurnEnded` forgets them all. Other events change nothing."""
        from hermes.agent import QuestionClosed, QuestionOpened, TurnEnded

        if isinstance(event, QuestionOpened):
            self.modals.opened(event.question)
        elif isinstance(event, QuestionClosed) and self._modals is not None:
            return self._modals.closed(event.id, event.outcome)
        elif isinstance(event, TurnEnded) and self._modals is not None:
            self._modals.clear()
        return []

    # -- the confirmation --------------------------------------------------------------------------

    def confirm(self, confirm: Confirm) -> None:
        self._painted = self._clock()
        self.confirming = Confirming(confirm, 0, self._clock() + CONFIRM_TIMEOUT)

    def move(self, step: int) -> None:
        state = self.confirming
        if state is not None:
            last = len(state.confirm.choices) - 1
            self.confirming = replace(state, selected=min(last, max(0, state.selected + step)))

    def choose(self, typed: str = "", *, index: int | None = None) -> tuple[Confirm, str | None] | None:
        """Close the confirmation with an answer for `hermes.slash.answer`: choice *index*, else the
        choice the typed text names (it wins over the highlighted row), else the highlighted choice."""
        state, self.confirming = self.confirming, None
        if state is None:
            return None
        choices = state.confirm.choices
        if index is not None:
            return state.confirm, choices[index].key if index < len(choices) else None
        from hermes.slash import confirm_choice

        return state.confirm, (confirm_choice(state.confirm, typed) if typed.strip() else None) or choices[
            state.selected].key

    def cancel(self) -> tuple[Confirm, str] | None:
        state, self.confirming = self.confirming, None
        return (state.confirm, "cancel") if state is not None else None

    def expired(self) -> Confirm | None:
        """The confirmation whose time ran out (answered as no input), once."""
        state = self.confirming
        if state is None or self._clock() < state.deadline:
            return None
        self.confirming = None
        return state.confirm

    def repaint_due(self) -> bool:
        """True once a second while a question is shown, every five seconds for a confirmation:
        the cadence `main` repaints their countdowns at (a quiet screen stays quiet between)."""
        if not self.shown:
            return False
        now = self._clock()
        if now - self._painted < (CONFIRM_REPAINT if self.confirming is not None else 1.0):
            return False
        self._painted = now
        return True

    # -- what they show ----------------------------------------------------------------------------

    def panel(self, columns: int, rows: int) -> Fragments:
        if self.confirming is not None:
            return confirm_panel(self.confirming, self.strings, columns=columns, rows=rows)
        return self._modals.panel(columns, rows) if self._modals is not None else []

    def hint(self) -> Fragments:
        state = self.confirming
        if state is None:
            return self._modals.hint() if self._modals is not None else []
        remaining = max(0, int(state.deadline - self._clock()))
        return [("class:hint", "  " + self.strings("cli.tui.hint_slash_confirm")),
                ("class:clarify-countdown", f"  ({remaining}s)")]

    def mark(self, glyph: str) -> list[tuple[str, str]]:
        """The composer's prompt while a confirmation is open (its answer is typed in the composer)."""
        return [("class:prompt-working", f"⚠ {glyph} ")]

    def placeholder(self) -> str:
        return self.strings("cli.tui.placeholder_choice")


__all__ = ["CONFIRM_TIMEOUT", "Confirming", "Prompts", "confirm_panel"]
