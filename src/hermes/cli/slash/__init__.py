"""Slash commands: one registry and one set of handlers for the REPL, the terminal UI and messaging.

- `registry`: the commands as data (`commands.json`) and the retired names (`Registry`, `SlashCommand`).
- `reply`: what a handler answers (`Reply`: toned lines, one `Effect`, a `Confirm`) and the `Host` a
  surface implements.
- `dispatch`: a typed line to its reply (`dispatch`), a confirmation's answer (`answer`), `HANDLERS`.
- `info`, `session`, `queue`, `settings`: the handlers. `_skills`: skill and bundle commands.
  `_config`: the choices saved to config.yaml.
"""

from hermes.cli.slash.dispatch import HANDLERS, answer, dispatch
from hermes.cli.slash.registry import Registry, SlashCommand, Surface, registry
from hermes.cli.slash.reply import Call, Choice, Confirm, Effect, Host, Reply, Span, Tone

__all__ = [
    "HANDLERS", "Call", "Choice", "Confirm", "Effect", "Host", "Registry", "Reply", "SlashCommand", "Span",
    "Surface", "Tone", "answer", "dispatch", "registry",
]
