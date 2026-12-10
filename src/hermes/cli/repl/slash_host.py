"""The REPL as a slash-command host (`hermes.slash.Host`)."""

from __future__ import annotations

from collections.abc import Mapping, MutableSequence, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.slash.registry import Surface

if TYPE_CHECKING:
    from hermes.cli.repl.app import Repl


class SlashHost:
    surface = Surface.CLI

    def __init__(self, repl: Repl) -> None:
        self._repl = repl
        self.home = repl.conversation.home
        self.config = repl.conversation.config
        self.environ = repl.conversation.environ
        self.strings = repl.strings
        self.cwd = Path.cwd()

    @property
    def busy(self) -> bool:
        return bool(self._repl.host and self._repl.host.busy)

    @property
    def queued(self) -> MutableSequence[str]:
        """Prompts waiting for the next turn (`/queue list`, `edit`, `rm`, `move` change them)."""
        return self._repl.host.pending if self._repl.host else []

    @property
    def session_id(self) -> str | None:
        return self._repl.host.session.id if self._repl.host else None

    def expand(self, text: str) -> str:
        from hermes.cli.repl.paste import expand

        return expand(text)

    def messages(self) -> Sequence[Mapping[str, Any]]:
        return self._repl.host.session.transcript.messages if self._repl.host else ()

    def setting(self, name: str) -> Any:
        if name == "help_header":
            return self._repl.view.skin.branding.get("help_header")
        return self._repl.settings.get(name)

    def set_setting(self, name: str, value: Any) -> None:
        self._repl.settings.set(name, value)
