"""`hermes pause`: its command paths, in the order its help lists them."""

from typing import Annotated

from hermes.cli.spec import A, Args, C


class Pause(Args):
    reason: Annotated[str | None, A('--reason', help='Optional reason stored in the sentinel and shown to users')]


NODES = (
    C(('pause',),
      handler='hermes.services.estop:pause_command',
      help='Emergency stop: pause cron/kanban dispatch and new gateway turns',
      description='Engage the global emergency stop. Halts NEW work only — cron dispatch, kanban dispatch, and new gateway turns — until `hermes resume`. Interactive CLI, TUI and Desktop turns are gateway turns, so they are held too: each gets "Hermes is paused" with the reason. Turns already running finish; in-flight work is never killed.',
      arguments=Pause),
)
