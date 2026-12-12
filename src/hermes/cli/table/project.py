"""`hermes project`: its command paths, in the order its help lists them."""

from hermes.cli.spec import A, C, S

_PROJECTS = 'hermes.services.projects:command'

NODES = (
    C(('project',),
      handler='hermes.cli.commands.group_help:main',
      help='Manage projects (named, multi-folder workspaces)',
      description='Projects are human-named workspaces that can span multiple folders / repos. They anchor desktop session grouping and, when bound to a kanban board, give tasks a deterministic worktree + branch convention. State is per-profile.',
      arguments=(
        S(dest='project_action'),
    )),
    C(('project', 'create'),
      handler=_PROJECTS,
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
      handler=_PROJECTS,
      aliases=('ls',),
      help='List projects',
      arguments=(
        A('--all', action='store_true', help='Include archived projects', dest='include_archived'),
    )),
    C(('project', 'show'),
      handler=_PROJECTS,
      help="Show a project's details",
      arguments=(
        A('project', help='Project id or slug'),
    )),
    C(('project', 'add-folder'),
      handler=_PROJECTS,
      help='Add a folder to a project',
      arguments=(
        A('project', help='Project id or slug'),
        A('path', help='Folder path'),
        A('--label'),
        A('--primary', action='store_true', help='Mark as primary repo'),
    )),
    C(('project', 'remove-folder'),
      handler=_PROJECTS,
      help='Remove a folder from a project',
      arguments=(
        A('project', help='Project id or slug'),
        A('path', help='Folder path'),
    )),
    C(('project', 'rename'),
      handler=_PROJECTS,
      help='Rename a project',
      arguments=(
        A('project', help='Project id or slug'),
        A('name', help='New name'),
    )),
    C(('project', 'set-primary'),
      handler=_PROJECTS,
      help='Set the primary folder',
      arguments=(
        A('project', help='Project id or slug'),
        A('path', help='Folder path (must already be in project)'),
    )),
    C(('project', 'use'),
      handler=_PROJECTS,
      help='Set the active project',
      arguments=(
        A('project', nargs='?', help='Project id or slug (omit to clear)'),
    )),
    C(('project', 'archive'),
      handler=_PROJECTS,
      help='Archive a project',
      arguments=(
        A('project', help='Project id or slug'),
    )),
    C(('project', 'restore'),
      handler=_PROJECTS,
      help='Restore an archived project',
      arguments=(
        A('project', help='Project id or slug'),
    )),
    C(('project', 'bind-board'),
      handler=_PROJECTS,
      help='Bind a kanban board to a project',
      arguments=(
        A('project', help='Project id or slug'),
        A('board', nargs='?', default='', help='Board slug (omit to unbind)'),
    )),
)
