"""`hermes completion`: its command paths, in the order its help lists them."""

from typing import Annotated

from hermes.cli.spec import A, Args, C


class Completion(Args):
    shell: Annotated[str, A('shell', nargs='?', default='bash', choices=['bash', 'zsh', 'fish'], help='Shell type (default: bash)')]


NODES = (
    C(('completion',),
      config_free=True,
      handler='hermes.cli.commands.completion:main',
      help='Print shell completion script (bash, zsh, or fish)',
      arguments=Completion),
)
