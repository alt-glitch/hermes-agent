"""`hermes acp`: its command paths, in the order its help lists them."""

from typing import Annotated

from hermes.cli.spec import SUPPRESS, A, Args, C


class Acp(Args):
    accept_hooks: Annotated[bool | None, A('--accept-hooks', action='store_true', default=SUPPRESS, help='Auto-approve unseen shell hooks without a TTY prompt (equivalent to HERMES_ACCEPT_HOOKS=1 / hooks_auto_accept: true).')]
    acp_version: Annotated[bool, A('--version', action='store_true', help='Print Hermes ACP version and exit', dest='acp_version')]
    check: Annotated[bool, A('--check', action='store_true', help='Verify ACP dependencies and adapter imports, then exit')]
    setup: Annotated[bool, A('--setup', action='store_true', help='Run interactive Hermes provider/model setup for ACP terminal auth')]
    setup_browser: Annotated[bool, A('--setup-browser', action='store_true', help="Install PM's pinned Chromium for browser_exec (idempotent).")]
    assume_yes: Annotated[bool, A('--yes', '-y', action='store_true', help='Accept all prompts (used by --setup-browser to skip the ~400 MB Chromium download confirmation).', dest='assume_yes')]


NODES = (
    C(('acp',),
      handler='hermes.cli.commands.acp:main',
      config_free=('setup', 'setup_browser'),
      help='Run Hermes Agent as an ACP (Agent Client Protocol) server',
      description='Start Hermes Agent in ACP mode for editor integration (VS Code, Zed, JetBrains)',
      arguments=Acp),
)
