"""The classic prompt's slash table, on top of the shared registry (`hermes.slash`).

- `terminal`: `/version` (the install facts live in this package), `/skin` (the skins are the REPL's).
- `voice`: `/voice` and `/wake`, on the REPL's own speech.
- `TABLE`: the shared groups the REPL's host serves, with these added: what the REPL hands `hermes.slash.dispatch`.
"""

from hermes.cli.repl.slash_host import SlashHost
from hermes.cli.slash import terminal, voice
from hermes.slash import Group, Host, Surface, bind, groups

OWN = Group[Host]({"version": terminal.version, "skin": terminal.skin})
SPEECH = Group[SlashHost]({"voice": voice.voice, "wake": voice.wake})

TABLE = bind(SlashHost).table(
    Surface.CLI, groups.BASE, groups.TERMINAL, groups.REVIEW, groups.REWIND, groups.QUEUE, groups.REPORTS,
    groups.CONFIG, groups.CONTEXT, groups.TOOLSETS, groups.PLATFORMS, groups.APPROVALS, OWN, SPEECH)

__all__ = ["TABLE"]

# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ += ["terminal", "voice"]
