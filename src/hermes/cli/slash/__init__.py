"""The slash commands only the terminal runs, on top of the shared registry (`hermes.slash`).

- `terminal`: `/version` (the install facts live in this package), `/skin` (the skins are the REPL's).
- `HANDLERS`: the shared handler table with these added: what the REPL hands `hermes.slash.dispatch`.
"""

from hermes.slash import HANDLERS as SHARED

HANDLERS = {
    **SHARED,
    "version": ("hermes.cli.slash.terminal:version", ("environ",)),
    "skin": ("hermes.cli.slash.terminal:skin", ("environ",)),
    "insights": ("hermes.services.insights:slash_insights", ()),
    "voice": ("hermes.cli.slash.voice:voice", ("speech",)),
    "wake": ("hermes.cli.slash.voice:wake", ("speech",)),
}

__all__ = ["HANDLERS"]

# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ += ["terminal", "voice"]
