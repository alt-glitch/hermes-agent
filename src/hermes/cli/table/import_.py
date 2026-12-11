"""`hermes import`: its command paths, in the order its help lists them."""

from hermes.cli.spec import A, C

NODES = (
    C(('import',),
      handler='hermes.services.backup:import_command',
      help='Restore a Hermes backup from a zip file',
      description='Extract a previously created Hermes backup into your Hermes home directory, restoring configuration, skills, sessions, and data',
      arguments=(
        A('zipfile', help='Path to the backup zip file'),
        A('--force', '-f', action='store_true', help='Overwrite existing files without confirmation'),
        A('--keep-host', action='store_true', help='Replace this agent with the backup but keep what its host set up: its Nous Portal sign-in, model/provider, tool-gateway, dashboard and scheduler settings, and NOUS_*/HERMES_* keys. A full backup of this agent is written first (the undo point). For Hermes Cloud agents'),
        A('--messaging-off', action='store_true', help='With --keep-host: every messaging bot the backup runs (Telegram, Discord, ...) arrives switched off, token and settings kept, so the computer it came from keeps answering. Turn each on on the Messaging page. The Desktop transfer passes it; an undo does not'),
        A('--routines-paused', action='store_true', help='With --keep-host: every scheduled job the backup brings arrives paused, so the computer it came from stays the only one running it. Resume each on the Routines page (or hermes cron resume). The Desktop transfer passes it; an undo does not'),
    )),
)
