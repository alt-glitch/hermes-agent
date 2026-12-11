"""`hermes import`: its command paths, in the order its help lists them."""

from typing import Annotated

from hermes.cli.spec import A, Args, C


class Import(Args):
    zipfile: Annotated[str, A('zipfile', help='Path to the backup zip file')]
    force: Annotated[bool, A('--force', '-f', action='store_true', help='Overwrite existing files without confirmation')]
    keep_host: Annotated[bool, A('--keep-host', action='store_true', help='Replace this agent with the backup but keep what its host set up: its Nous Portal sign-in, model/provider, tool-gateway, dashboard and scheduler settings, and NOUS_*/HERMES_* keys. A full backup of this agent is written first (the undo point). For Hermes Cloud agents')]
    messaging_off: Annotated[bool, A('--messaging-off', action='store_true', help='With --keep-host: every messaging bot the backup runs (Telegram, Discord, ...) arrives switched off, token and settings kept, so the computer it came from keeps answering. Turn each on on the Messaging page. The Desktop transfer passes it; an undo does not')]
    routines_paused: Annotated[bool, A('--routines-paused', action='store_true', help='With --keep-host: every scheduled job the backup brings arrives paused, so the computer it came from stays the only one running it. Resume each on the Routines page (or hermes cron resume). The Desktop transfer passes it; an undo does not')]


NODES = (
    C(('import',),
      handler='hermes.services.backup:import_command',
      help='Restore a Hermes backup from a zip file',
      description='Extract a previously created Hermes backup into your Hermes home directory, restoring configuration, skills, sessions, and data',
      arguments=Import),
)
