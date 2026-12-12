"""`hermes memory`: its command paths, in the order its help lists them."""

from hermes.cli.spec import A, C, S, handlers

_memory = handlers('hermes.cli.commands.memory')

NODES = (
    C(('memory',),
      handler=_memory('main'),
      help='Configure external memory provider',
      description='Set up and manage external memory provider plugins.\n\nCatalog providers (e.g. honcho, hindsight, supermemory,\nmem0, openviking, holographic): hermes plugins install <name>.\n\nOnly one external provider can be active at a time.\nBuilt-in memory (MEMORY.md/USER.md) is always active.',
      arguments=(
        S(dest='memory_command'),
    )),
    C(('memory', 'setup'),
      handler=_memory('setup'),
      help='Interactive provider selection and configuration',
      arguments=(
        A('provider', nargs='?', help='Provider to configure directly (e.g. honcho), skipping the picker'),
    )),
    C(('memory', 'status'),
      help='Show current memory provider config',
      handler=_memory('status')),
    C(('memory', 'off'),
      handler=_memory('off'),
      help='Disable external provider (built-in only)'),
    C(('memory', 'reset'),
      handler=_memory('reset'),
      help='Erase all built-in memory (MEMORY.md and USER.md)',
      arguments=(
        A('--yes', '-y', action='store_true', help='Skip confirmation prompt'),
        A('--target', default='all', choices=['all', 'memory', 'user'], help="Which store to reset: 'all' (default), 'memory', or 'user'"),
    )),
)
