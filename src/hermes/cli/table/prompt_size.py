"""`hermes prompt-size`: its command paths, in the order its help lists them."""

from typing import Annotated

from hermes.cli.spec import A, Args, C


class PromptSize(Args):
    platform: Annotated[str, A('--platform', default='cli',
                               help='Platform to simulate (cli, telegram, discord, ...). Default: cli')]
    json: Annotated[bool, A('--json', action='store_true', help='Emit the breakdown as JSON')]


NODES = (
    C(('prompt-size',),
      config_free=True,
      help='Show a byte breakdown of the system prompt + tool schemas',
      description='Report the fixed prompt budget for a fresh session: system prompt total, skills index, memory, user profile, and tool-schema JSON. Runs offline (no API call).',
      handler='hermes.cli.commands.prompt_size:main',
      arguments=PromptSize,
    ),
)
