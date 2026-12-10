"""`hermes project` and its subcommands.

Written once from the original argparse tree by scripts/cli/extract_command_table.py; edited by
hand since. One C(...) per command path: its row in the parent's list, the parser's keywords, the
add_argument calls in order (A), the subparsers action at its position (S), set_defaults data and
the handler (LEGACY unless named).
"""

from hermes_agent.cli.spec import A, C, S

NODES = (
    C(('project',),
      help='Manage projects (named, multi-folder workspaces)',
      description='Projects are human-named workspaces that can span multiple folders / repos. They anchor desktop session grouping and, when bound to a kanban board, give tasks a deterministic worktree + branch convention. State is per-profile.',
      arguments=(
        S(dest='project_action'),
    )),
    C(('project', 'create'),
      help='Create a new project',
      arguments=(
        A('name', help="Human name, e.g. 'Hermes Agent'"),
        A('folders', nargs='*', help='Folder paths to include (first = primary)'),
        A('--slug', help='Explicit slug override'),
        A('--primary', help='Primary repo path', metavar='PATH'),
        A('--description'),
        A('--icon'),
        A('--color'),
        A('--board', help='Bind a kanban board', metavar='SLUG'),
        A('--use', action='store_true', help='Set as the active project'),
    )),
    C(('project', 'list'),
      aliases=('ls',),
      help='List projects',
      arguments=(
        A('--all', action='store_true', help='Include archived projects', dest='include_archived'),
    )),
    C(('project', 'show'),
      help="Show a project's details",
      arguments=(
        A('project', help='Project id or slug'),
    )),
    C(('project', 'add-folder'),
      help='Add a folder to a project',
      arguments=(
        A('project', help='Project id or slug'),
        A('path', help='Folder path'),
        A('--label'),
        A('--primary', action='store_true', help='Mark as primary repo'),
    )),
    C(('project', 'remove-folder'),
      help='Remove a folder from a project',
      arguments=(
        A('project', help='Project id or slug'),
        A('path', help='Folder path'),
    )),
    C(('project', 'rename'),
      help='Rename a project',
      arguments=(
        A('project', help='Project id or slug'),
        A('name', help='New name'),
    )),
    C(('project', 'set-primary'),
      help='Set the primary folder',
      arguments=(
        A('project', help='Project id or slug'),
        A('path', help='Folder path (must already be in project)'),
    )),
    C(('project', 'use'),
      help='Set the active project',
      arguments=(
        A('project', nargs='?', help='Project id or slug (omit to clear)'),
    )),
    C(('project', 'archive'),
      help='Archive a project',
      arguments=(
        A('project', help='Project id or slug'),
    )),
    C(('project', 'restore'),
      help='Restore an archived project',
      arguments=(
        A('project', help='Project id or slug'),
    )),
    C(('project', 'bind-board'),
      help='Bind a kanban board to a project',
      arguments=(
        A('project', help='Project id or slug'),
        A('board', nargs='?', default='', help='Board slug (omit to unbind)'),
    )),
)
