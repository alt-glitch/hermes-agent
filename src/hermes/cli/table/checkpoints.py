"""Commands for inspecting and maintaining a profile's filesystem checkpoints."""

from typing import Annotated

from hermes.cli.spec import A, Args, C, S


class Status(Args):
    limit: Annotated[int, A('--limit', default=20, type=int, help='Max projects to list (default 20)')]


class List(Args):
    limit: Annotated[int, A('--limit', default=20, type=int)]


class Prune(Args):
    retention_days: Annotated[int, A('--retention-days', default=7, type=int, help='Drop projects whose last_touch is older than N days (default 7)')]
    max_size_mb: Annotated[int, A('--max-size-mb', default=500, type=int, help='After orphan/stale prune, drop oldest commits per project until total size <= this (default 500)')]
    keep_orphans: Annotated[bool, A('--keep-orphans', action='store_true', help='Skip deleting projects whose workdir no longer exists')]
    force: Annotated[bool, A('-f', '--force', action='store_true', help='Skip the orphan-deletion confirmation prompt')]


class Clear(Args):
    force: Annotated[bool, A('-f', '--force', action='store_true', help='Skip confirmation prompt')]


NODES = (
    C(('checkpoints',),
      help='Inspect / prune / clear ~/.hermes/checkpoints/',
      description='Manage the filesystem checkpoint store — the shadow git repo hermes uses to snapshot working directories before write_file/patch/terminal calls. Lets you see how much space checkpoints occupy, force a prune, or wipe the base.',
      config_free=True,
      handler='hermes.cli.commands.checkpoints:overview',
      arguments=(S(dest='checkpoints_command', metavar='COMMAND'),)),
    C(('checkpoints', 'status'),
      help='Show total size, project count, and per-project breakdown',
      config_free=True,
      handler='hermes.cli.commands.checkpoints:status', arguments=Status),
    C(('checkpoints', 'list'),
      help="Alias for 'status'",
      config_free=True,
      handler='hermes.cli.commands.checkpoints:status', arguments=List),
    C(('checkpoints', 'prune'),
      help='Delete orphan/stale checkpoints and GC the store',
      config_free=True,
      handler='hermes.cli.commands.checkpoints:prune', arguments=Prune),
    C(('checkpoints', 'clear'),
      help='Delete the entire checkpoint base (all /rollback history)',
      config_free=True,
      handler='hermes.cli.commands.checkpoints:clear', arguments=Clear),
    C(('checkpoints', 'clear-legacy'),
      help='Delete only the legacy-<ts>/ archives from v1 migration',
      config_free=True,
      handler='hermes.cli.commands.checkpoints:clear_legacy', arguments=Clear),
)
