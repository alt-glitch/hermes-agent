"""`hermes memory`: its command paths, in the order its help lists them."""

from typing import Annotated

from hermes.cli.spec import A, Args, C, S


class Memory(Args):
    memory_command: Annotated[str | None, S(dest='memory_command')]


class MemorySetup(Args):
    provider: Annotated[str | None, A('provider', nargs='?', help='Provider to configure directly (e.g. honcho), skipping the picker')]


class MemoryReset(Args):
    yes: Annotated[bool, A('--yes', '-y', action='store_true', help='Skip confirmation prompt')]
    target: Annotated[str, A('--target', default='all', choices=['all', 'memory', 'user'], help="Which store to reset: 'all' (default), 'memory', or 'user'")]


NODES = (
    C(('memory',),
      handler='hermes.cli.commands.memory:main',
      help='Configure external memory provider',
      description='Set up and manage external memory provider plugins.\n\nCatalog providers (e.g. honcho, hindsight, supermemory,\nmem0, openviking, holographic): hermes plugins install <name>.\n\nOnly one external provider can be active at a time.\nBuilt-in memory (MEMORY.md/USER.md) is always active.',
      arguments=Memory),
    C(('memory', 'setup'),
      handler='hermes.cli.commands.memory:setup',
      help='Interactive provider selection and configuration',
      arguments=MemorySetup),
    C(('memory', 'status'),
      help='Show current memory provider config',
      handler='hermes.cli.commands.memory:status'),
    C(('memory', 'off'),
      handler='hermes.cli.commands.memory:off',
      help='Disable external provider (built-in only)'),
    C(('memory', 'reset'),
      handler='hermes.cli.commands.memory:reset',
      help='Erase all built-in memory (MEMORY.md and USER.md)',
      arguments=MemoryReset),
)
