"""`hermes console`: its command paths, in the order its help lists them."""

from hermes.cli.spec import C

NODES = (
    C(('console',),
      help='Open the safe Hermes command console',
      description='Open a curated Hermes command REPL. This is not a raw shell and does not expose the full Hermes CLI.'),
)
