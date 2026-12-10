"""`hermes prompt-size`: its command paths, in the order its help lists them."""

from hermes.cli.spec import A, C

NODES = (
    C(('prompt-size',),
      config_free=True,
      help='Show a byte breakdown of the system prompt + tool schemas',
      description='Report the fixed prompt budget for a fresh session: system prompt total, skills index, memory, user profile, and tool-schema JSON. Runs offline (no API call).',
      arguments=(
        A('--platform', default='cli', help='Platform to simulate (cli, telegram, discord, ...). Default: cli'),
        A('--json', action='store_true', help='Emit the breakdown as JSON'),
    )),
)
