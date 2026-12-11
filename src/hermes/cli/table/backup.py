"""`hermes backup`: its command paths, in the order its help lists them."""

from typing import Annotated

from hermes.cli.spec import A, Args, C, T


class Backup(Args):
    output: Annotated[str | None, A('-o', '--output', help='Output path for the zip file (default: ~/hermes-backup-<timestamp>.zip)')]
    quick: Annotated[bool, A('-q', '--quick', action='store_true', help='Quick snapshot: only critical state files (config, state.db, .env, auth, cron)')]
    label: Annotated[str | None, A('-l', '--label', help='Label for the snapshot (only used with --quick)')]
    keep: Annotated[int, A('-k', '--keep', default=3, type=T('hermes.cli.types:keep_count'), help='After a full backup, delete older hermes-backup-*.zip files in the output directory beyond the newest N (default 3; 0 keeps everything)', metavar='N')]
    routines_paused: Annotated[bool, A('--routines-paused', action='store_true', help="Every scheduled job in the archive is paused (this machine's own jobs keep running), so the agent it is restored on never runs a routine this machine also runs. The Hermes Cloud transfer passes it")]


NODES = (
    C(('backup',),
      handler='hermes.services.backup:backup_command',
      help='Back up Hermes home directory to a zip file',
      description='Create a zip archive of your entire Hermes configuration, skills, sessions, and data (excludes the hermes-agent codebase). Use --quick for a fast snapshot of just critical state files.',
      arguments=Backup),
)
