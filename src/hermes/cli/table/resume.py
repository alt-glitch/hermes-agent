"""`hermes resume`: its command paths, in the order its help lists them."""

from hermes.cli.spec import C

NODES = (
    C(('resume',),
      handler='hermes.services.estop:resume_command',
      help='Lift the emergency stop set by `hermes pause`',
      description='Remove the ESTOP sentinel; dispatch resumes on the next tick.'),
)
