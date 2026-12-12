"""Completion of slash commands in the composer: `/ex` offers `/exit` with its description, an
alias says which command it stands for. Only the command word completes; arguments do not yet."""

from collections.abc import Callable, Iterator
from typing import TYPE_CHECKING

from prompt_toolkit.completion import Completer, Completion

if TYPE_CHECKING:
    from prompt_toolkit.completion import CompleteEvent
    from prompt_toolkit.document import Document

Strings = Callable[..., str]
_PICKERS = frozenset({"model", "skin", "personality"})  # bare, they open a picker: no trailing space


class SlashCompleter(Completer):
    def __init__(self, strings: Strings, skills: Callable[[], list[tuple[str, str]]] | None = None) -> None:
        self._skills = skills
        self._strings = strings
        self._rows: list[tuple[str, str]] | None = None

    def _commands(self) -> list[tuple[str, str]]:
        """(name, description) for every terminal command and alias, in the registry's order."""
        if self._rows is None:
            from hermes.slash.registry import Surface, registry

            rows: list[tuple[str, str]] = []
            for command in registry().commands:
                if not command.runs_on(Surface.CLI):
                    continue
                rows.append((command.name, command.description))
                rows += [(alias, f"{command.description} (alias for /{command.name})") for alias in command.aliases]
            self._rows = rows
        return self._rows

    def get_completions(self, document: Document, complete_event: CompleteEvent) -> Iterator[Completion]:
        text = document.text_before_cursor
        if not text.startswith("/") or " " in text:
            return
        word = text[1:]
        rows = self._commands()
        if self._skills is not None:
            rows = [*rows, *self._skills()]
        for name, description in rows:
            if name.startswith(word):
                # an exact match completes to itself plus a space: prompt_toolkit hides a no-op completion
                text = f"{name} " if name == word and name not in _PICKERS else name
                yield Completion(text, start_position=-len(word), display=f"/{name}", display_meta=description)
