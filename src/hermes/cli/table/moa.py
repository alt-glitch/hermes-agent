"""`hermes moa`: its command paths, in the order its help lists them."""

from hermes.cli.spec import A, C, S

NODES = (
    C(('moa',),
      help='Configure Mixture of Agents provider/model slots',
      description='Configure the provider/model set used by /moa <prompt>.',
      handler='hermes.services.setup.moa:list_command',
      arguments=(
        S(dest='moa_command'),
    )),
    C(('moa', 'list'),
      aliases=('ls',),
      help='Show current MoA model slots',
      handler='hermes.services.setup.moa:list_command'),
    C(('moa', 'configure'),
      aliases=('config',),
      help='Interactively pick MoA models',
      handler='hermes.services.setup.moa:configure_command',
      arguments=(
        A('name', nargs='?', help='Preset name to create or update'),
    )),
    C(('moa', 'delete'),
      aliases=('rm',),
      help='Delete a MoA preset',
      handler='hermes.services.setup.moa:delete_command',
      arguments=(
        A('name', help='Preset name to delete'),
    )),
)
