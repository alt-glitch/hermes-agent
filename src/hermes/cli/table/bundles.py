"""The commands for profile-local skill bundles."""

from typing import Annotated

from hermes.cli.spec import A, Args, C, S, handlers


class Name(Args):
    name: Annotated[str, A('name', help='Bundle name')]


class Create(Args):
    name: Annotated[str, A('name', help='Bundle name (becomes the /slash command)')]
    skill: Annotated[list[str], A('--skill', '-s', action='append', default=[], help='Skill name to include (repeat for multiple)')]
    description: Annotated[str, A('--description', '-d', default='', help='Human-readable description shown in /help and `hermes bundles list`')]
    instruction: Annotated[str, A('--instruction', '-i', default='', help='Extra guidance prepended to the loaded skill content')]
    force: Annotated[bool, A('--force', '-f', action='store_true', help='Overwrite an existing bundle with the same name')]


_bundles = handlers("hermes.cli.commands.bundles")

NODES = (
    C(('bundles',), handler=_bundles('list_bundles'),
      help='Create, list, and manage skill bundles (aliases for multiple skills)',
      description='Skill bundles let you load several skills under one slash command. `/<bundle>` from the CLI or gateway loads every referenced skill at once.',
      arguments=(S(dest='bundles_action'),)),
    C(('bundles', 'list'), handler=_bundles('list_bundles'),
      help='List installed skill bundles'),
    C(('bundles', 'show'), handler=_bundles('show'),
      help="Show one bundle's contents", arguments=Name),
    C(('bundles', 'create'), handler=_bundles('create'),
      help='Create a new skill bundle',
      description='Create a new bundle. Skills can be passed via --skill (repeat for multiple) or entered interactively when omitted.',
      arguments=Create),
    C(('bundles', 'delete'), handler=_bundles('delete'),
      help='Delete a skill bundle', arguments=Name),
    C(('bundles', 'reload'), handler=_bundles('reload'),
      help='Re-scan the bundles directory and report changes'),
)
