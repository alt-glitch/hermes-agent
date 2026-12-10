"""`hermes bundles` and its subcommands.

Written once from the original argparse tree by scripts/cli/extract_command_table.py; edited by
hand since. One C(...) per command path: its row in the parent's list, the parser's keywords, the
add_argument calls in order (A), the subparsers action at its position (S), set_defaults data and
the handler (LEGACY unless named).
"""

from hermes_agent.cli.spec import A, C, S

NODES = (
    C(('bundles',),
      help='Create, list, and manage skill bundles (aliases for multiple skills)',
      description='Skill bundles let you load several skills under one slash command. `/<bundle>` from the CLI or gateway loads every referenced skill at once.',
      arguments=(
        S(dest='bundles_action'),
    )),
    C(('bundles', 'list'),
      help='List installed skill bundles'),
    C(('bundles', 'show'),
      help="Show one bundle's contents",
      arguments=(
        A('name', help='Bundle name'),
    )),
    C(('bundles', 'create'),
      help='Create a new skill bundle',
      description='Create a new bundle. Skills can be passed via --skill (repeat for multiple) or entered interactively when omitted.',
      arguments=(
        A('name', help='Bundle name (becomes the /slash command)'),
        A('--skill', '-s', action='append', default=[], help='Skill name to include (repeat for multiple)'),
        A('--description', '-d', default='', help='Human-readable description shown in /help and `hermes bundles list`'),
        A('--instruction', '-i', default='', help='Extra guidance prepended to the loaded skill content'),
        A('--force', '-f', action='store_true', help='Overwrite an existing bundle with the same name'),
    )),
    C(('bundles', 'delete'),
      help='Delete a skill bundle',
      arguments=(
        A('name', help='Bundle name'),
    )),
    C(('bundles', 'reload'),
      help='Re-scan the bundles directory and report changes'),
)
