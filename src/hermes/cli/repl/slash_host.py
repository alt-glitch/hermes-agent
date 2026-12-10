"""The REPL as a slash-command host (`hermes.cli.slash.reply.Host`)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.cli.slash.registry import Surface

if TYPE_CHECKING:
    from hermes.cli.repl.app import Repl


class SlashHost:
    surface = Surface.CLI

    def __init__(self, repl: Repl) -> None:
        self._repl = repl
        self.home = repl.conversation.home
        self.config = repl.conversation.config
        self.strings = repl.strings
        self.cwd = Path.cwd()

    @property
    def busy(self) -> bool:
        return bool(self._repl.host and self._repl.host.busy)

    @property
    def session_id(self) -> str | None:
        return self._repl.host.session.id if self._repl.host else None

    def messages(self) -> Sequence[Mapping[str, Any]]:
        return self._repl.host.session.transcript.messages if self._repl.host else ()

    def setting(self, name: str) -> Any:
        if name == "help_header":
            return self._repl.view.skin.branding.get("help_header")
        return self._repl.settings.get(name)

    def set_setting(self, name: str, value: Any) -> None:
        self._repl.settings.set(name, value)
