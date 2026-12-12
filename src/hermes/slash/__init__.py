"""Slash commands: one registry, one dispatch and the shared handlers, for every surface (the REPL,
the terminal UI and desktop through `hermes.rpc`, messaging through `hermes.gateway`).

It sits beside `hermes.agent` (layer 3): the surfaces above import it, and its handlers may use
the stores, tools and the agent below. A surface adds the commands only it can answer with its own
handler table (`hermes.cli.slash.HANDLERS`).

- `registry`: the commands as data (`commands.json`, main's rows) and the retired names
  (`Registry`, `SlashCommand`, `Surface`, `Busy`).
- `reply`: what a handler answers (`Reply`: toned lines, one `Effect`, a `Confirm`) and the `Host`
  a surface implements.
- `dispatch`: a typed line to its reply (`dispatch`), a confirmation's answer (`answer`), `HANDLERS`.
- `info`, `session`, `queue`, `settings`: the shared handlers. `skills`: skill and bundle commands.
  `config`: the choices saved to config.yaml (`save`).
"""

from hermes.slash.config import save
from hermes.slash.dispatch import HANDLERS, Handlers, answer, confirm_choice, dispatch, not_built, split
from hermes.slash.registry import Busy, Registry, SlashCommand, Surface, normalize, registry
from hermes.slash.reply import Call, Choice, Confirm, Effect, Host, Line, Queued, Reply, Span, Tone, indent
from hermes.slash.session import relative_time

__all__ = [
    "HANDLERS", "Busy", "Call", "Choice", "Confirm", "Effect", "Handlers", "Host", "Line", "Queued", "Registry",
    "Reply", "SlashCommand", "Span", "Surface", "Tone", "answer", "confirm_choice", "dispatch", "indent", "normalize",
    "not_built", "registry", "relative_time", "save", "split",
]

# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ += ["info", "model", "queue", "reply", "reports", "session", "settings", "skills"]
