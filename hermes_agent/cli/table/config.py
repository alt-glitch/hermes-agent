"""`hermes config` and its subcommands.

Written once from the original argparse tree by scripts/cli/extract_command_table.py; edited by
hand since. One C(...) per command path: its row in the parent's list, the parser's keywords, the
add_argument calls in order (A), the subparsers action at its position (S), set_defaults data and
the handler (LEGACY unless named).
"""

from hermes_agent.cli.spec import A, C, Need, S

NODES = (
    C(('config',),
      handler='hermes_agent.cli.commands.config:show', needs=frozenset({Need.USER_CONFIG}),
      help='View and edit configuration',
      description='Manage Hermes Agent configuration',
      arguments=(
        S(dest='config_command'),
    )),
    C(('config', 'show'),
      handler='hermes_agent.cli.commands.config:show', needs=frozenset({Need.USER_CONFIG}),
      help='Show current configuration'),
    C(('config', 'edit'),
      help='Open config file in editor'),
    C(('config', 'get'),
      handler='hermes_agent.cli.commands.config:get', needs=frozenset({Need.USER_CONFIG}),
      help='Print a resolved configuration value',
      arguments=(
        A('key', nargs='?', help='Configuration key (e.g., model)'),
        A('--json', action='store_true', help='Print value as JSON'),
        A('--raw', action='store_true', help='Print credential values unmasked (default masks api_key/token/secret-shaped values)'),
    )),
    C(('config', 'set'),
      help='Set a configuration value',
      arguments=(
        A('key', nargs='?', help='Configuration key (e.g., model, terminal.backend)'),
        A('value', nargs='?', help='Value to set'),
        A('--force', action='store_true', help="Write a key the running version doesn't recognize: an unknown path under a known section is otherwise refused, and an unknown top-level key is written with a notice."),
    )),
    C(('config', 'unset'),
      help='Remove a configuration value',
      arguments=(
        A('key', nargs='?', help='Configuration key to remove'),
    )),
    C(('config', 'path'),
      handler='hermes_agent.cli.commands.config_paths:config_path',
      help='Print config file path'),
    C(('config', 'env-path'),
      handler='hermes_agent.cli.commands.config_paths:env_path',
      help='Print .env file path'),
    C(('config', 'check'),
      help='Check for missing/outdated config'),
    C(('config', 'migrate'),
      help='Update config with new options'),
)
