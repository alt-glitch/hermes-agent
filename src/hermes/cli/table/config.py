"""`hermes config`: its command paths, in the order its help lists them."""

from typing import Annotated

from hermes.cli.spec import A, Args, C, S


class ConfigGet(Args):
    key: Annotated[str | None, A('key', nargs='?', help='Configuration key (e.g., model)')]
    json: Annotated[bool, A('--json', action='store_true', help='Print value as JSON')]
    raw: Annotated[bool, A('--raw', action='store_true', help='Print credential values unmasked (default masks api_key/token/secret-shaped values)')]


class ConfigSet(Args):
    key: Annotated[str | None, A('key', nargs='?', help='Configuration key (e.g., model, terminal.backend)')]
    value: Annotated[str | None, A('value', nargs='?', help='Value to set')]
    force: Annotated[bool, A('--force', action='store_true', help="Write a key the running version doesn't recognize: an unknown path under a known section is otherwise refused, and an unknown top-level key is written with a notice.")]


class ConfigUnset(Args):
    key: Annotated[str | None, A('key', nargs='?', help='Configuration key to remove')]


class Config(Args):
    config_command: Annotated[str | None, S(dest='config_command')]


NODES = (
    C(('config',),
      config_free=True,
      handler='hermes.cli.commands.config:show',
      help='View and edit configuration',
      description='Manage Hermes Agent configuration',
      arguments=Config),
    C(('config', 'show'),
      config_free=True,
      handler='hermes.cli.commands.config:show',
      help='Show current configuration'),
    C(('config', 'edit'),
      handler='hermes.cli.commands.config.write:edit',
      help='Open config file in editor'),
    C(('config', 'get'),
      config_free=True,
      handler='hermes.cli.commands.config:get',
      help='Print a resolved configuration value',
      arguments=ConfigGet),
    C(('config', 'set'),
      handler='hermes.cli.commands.config.write:set_value',
      help='Set a configuration value',
      arguments=ConfigSet),
    C(('config', 'unset'),
      handler='hermes.cli.commands.config.write:unset_value',
      help='Remove a configuration value',
      arguments=ConfigUnset),
    C(('config', 'path'),
      config_free=True,
      handler='hermes.cli.commands.config.locations:config_path',
      help='Print config file path'),
    C(('config', 'env-path'),
      config_free=True,
      handler='hermes.cli.commands.config.locations:env_path',
      help='Print .env file path'),
    C(('config', 'check'),
      config_free=True,
      handler='hermes.cli.commands.config.check:check',
      help='Check for missing/outdated config'),
    C(('config', 'migrate'),
      handler='hermes.cli.commands.config.check:migrate',
      help='Update config with new options'),
)
