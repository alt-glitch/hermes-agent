"""`hermes backup` and its subcommands.

Written once from the original argparse tree by scripts/cli/extract_command_table.py; edited by
hand since. One C(...) per command path: its row in the parent's list, the parser's keywords, the
add_argument calls in order (A), the subparsers action at its position (S), set_defaults data and
the handler (LEGACY unless named).
"""

from hermes_agent.cli.spec import A, C, T

NODES = (
    C(('backup',),
      help='Back up Hermes home directory to a zip file',
      description='Create a zip archive of your entire Hermes configuration, skills, sessions, and data (excludes the hermes-agent codebase). Use --quick for a fast snapshot of just critical state files.',
      arguments=(
        A('-o', '--output', help='Output path for the zip file (default: ~/hermes-backup-<timestamp>.zip)'),
        A('-q', '--quick', action='store_true', help='Quick snapshot: only critical state files (config, state.db, .env, auth, cron)'),
        A('-l', '--label', help='Label for the snapshot (only used with --quick)'),
        A('-k', '--keep', default=3, type=T('hermes_cli.subcommands.backup:_non_negative_keep'), help='After a full backup, delete older hermes-backup-*.zip files in the output directory beyond the newest N (default 3; 0 keeps everything)', metavar='N'),
        A('--routines-paused', action='store_true', help="Every scheduled job in the archive is paused (this machine's own jobs keep running), so the agent it is restored on never runs a routine this machine also runs. The Hermes Cloud transfer passes it"),
    )),
)
