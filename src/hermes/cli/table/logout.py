"""`hermes logout`: its command paths, in the order its help lists them."""

from hermes.cli.spec import A, C

NODES = (
    C(('logout',),
      handler='hermes.cli.commands.auth:logout',
      help='Clear authentication for an inference provider',
      description='Remove stored credentials and reset provider config',
      arguments=(
        A('--provider', choices=['nous', 'openai-codex', 'xai-oauth'], help='Provider to log out from (default: active provider)'),
    )),
)
