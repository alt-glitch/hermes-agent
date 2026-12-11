"""`hermes status`: its command paths, in the order its help lists them."""

from hermes.cli.spec import A, C

NODES = (
    C(('status',),
      config_free=True,
      handler='hermes.cli.commands.status:main',
      help='Show status of all components',
      description='Display status of Hermes Agent components',
      arguments=(
        A('--full', '--all', action='store_true', help='Show every section (keys redacted) instead of the one-screen summary'),
        A('--deep', action='store_true', help='Run deep checks (implies --full; may take longer)'),
    )),
)
