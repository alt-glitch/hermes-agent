"""`hermes setup`: its command paths, in the order its help lists them."""

from typing import Annotated

from hermes.cli.spec import A, Args, C


class Setup(Args):
    section: Annotated[str | None, A('section', nargs='?', choices=['model', 'tts', 'terminal', 'gateway', 'tools', 'telemetry', 'agent'], help='Run a specific setup section instead of the full wizard')]
    non_interactive: Annotated[bool, A('--non-interactive', action='store_true', help='Non-interactive mode (use defaults/env vars)')]
    reset: Annotated[bool, A('--reset', action='store_true', help='Reset configuration to defaults')]
    reconfigure: Annotated[bool, A('--reconfigure', action='store_true', help="(Default on existing installs.) Re-run the full wizard, showing current values as defaults. Kept for backwards compatibility — a bare 'hermes setup' now does this.")]
    quick: Annotated[bool, A('--quick', action='store_true', help='On existing installs: only prompt for items that are missing or unset, instead of running the full reconfigure wizard.')]
    portal: Annotated[bool, A('--portal', action='store_true', help='One-shot Nous Portal setup: log in via OAuth, pick a Nous model, set Nous as the inference provider, and opt into the Tool Gateway. Skips the rest of the wizard.')]


NODES = (
    C(('setup',),
      handler='hermes.services.setup:setup',
      help='Interactive setup wizard',
      description='Configure Hermes Agent with an interactive wizard. Run a specific section: hermes setup model|tts|terminal|gateway|tools|telemetry|agent',
      arguments=Setup),
)
