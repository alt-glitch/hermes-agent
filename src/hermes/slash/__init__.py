"""Slash commands: one registry, one dispatch and the shared handlers, for every surface (the REPL,
the terminal UI and desktop through `hermes.rpc`, messaging through `hermes.gateway`).

It sits beside `hermes.agent` (layer 3): the surfaces above import it, and its handlers may use
the stores, tools and the agent below. A surface adds the commands only it can answer with its own
table (`table.Table`, built from the shared `groups` and its own).

- `registry`: the commands as data (`commands.json`, main's rows) and the retired names
  (`Registry`, `SlashCommand`, `Surface`, `Busy`).
- `reply`: what a handler answers (`Reply`: toned lines, one `Effect`, a `Confirm`) and the `Host`
  a surface implements.
- `dispatch`: a typed line to its reply (`dispatch`), a confirmation's answer (`answer`).
- `table`: a surface's table of handlers (`Group`, `Table`, `Refused`); `groups`: the shared handlers by capability.
- `info`, `session`, `queue`, `settings`: the shared handlers. `skills`: skill and bundle commands.
  `config`: the choices saved to config.yaml (`save`).
"""

from hermes.slash.config import save
from hermes.slash.dispatch import answer, confirm_choice, dispatch, not_built, plugin_command, split
from hermes.slash.registry import Busy, Registry, SlashCommand, Surface, normalize, registry
from hermes.slash.reply import Call, Choice, Confirm, Effect, Host, Line, Queued, Reply, Span, Tone, indent
from hermes.slash.session import relative_time
from hermes.slash.table import Group, Refused, Table, bind

__all__ = [
    "Busy", "Call", "Choice", "Confirm", "Effect", "Group", "Host", "Line", "Queued", "Refused", "Registry", "Reply",
    "SlashCommand", "Span", "Surface", "Table", "Tone", "answer", "bind", "confirm_choice", "dispatch", "indent",
    "normalize", "not_built", "plugin_command", "registry", "relative_time", "save", "split",
]

# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ += ["agents", "compress", "goal_command", "goals", "groups", "info", "insights", "live", "model", "queue",
            "reply", "reports", "session", "settings", "skills", "subcommands", "table"]
