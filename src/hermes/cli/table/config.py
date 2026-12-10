"""`hermes config`: its command paths, in the order its help lists them."""

from hermes.cli.spec import A, C, S

NODES = (
    C(('config',),
      config_free=True,
      handler='hermes.cli.commands.config:show',
      help='View and edit configuration',
      description='Manage Hermes Agent configuration',
      arguments=(
        S(dest='config_command'),
    )),
    C(('config', 'show'),
      config_free=True,
      handler='hermes.cli.commands.config:show',
      help='Show current configuration'),
    C(('config', 'edit'),
      help='Open config file in editor'),
    C(('config', 'get'),
      config_free=True,
      handler='hermes.cli.commands.config:get',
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
      config_free=True,
      handler='hermes.cli.commands.config_paths:config_path',
      help='Print config file path'),
    C(('config', 'env-path'),
      config_free=True,
      handler='hermes.cli.commands.config_paths:env_path',
      help='Print .env file path'),
    C(('config', 'check'),
      config_free=True,
      help='Check for missing/outdated config'),
    C(('config', 'migrate'),
      help='Update config with new options'),
)
