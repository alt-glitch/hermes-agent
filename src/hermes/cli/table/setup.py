"""`hermes setup`: its command paths, in the order its help lists them."""

from hermes.cli.spec import A, C

NODES = (
    C(('setup',),
      handler='hermes.cli.commands.setup:main',
      help='Interactive setup wizard',
      description='Configure Hermes Agent with an interactive wizard. Run a specific section: hermes setup model|tts|terminal|gateway|tools|telemetry|agent',
      arguments=(
        A('section', nargs='?', choices=['model', 'tts', 'terminal', 'gateway', 'tools', 'telemetry', 'agent'], help='Run a specific setup section instead of the full wizard'),
        A('--non-interactive', action='store_true', help='Non-interactive mode (use defaults/env vars)'),
        A('--reset', action='store_true', help='Reset configuration to defaults'),
        A('--reconfigure', action='store_true', help="(Default on existing installs.) Re-run the full wizard, showing current values as defaults. Kept for backwards compatibility — a bare 'hermes setup' now does this."),
        A('--quick', action='store_true', help='On existing installs: only prompt for items that are missing or unset, instead of running the full reconfigure wizard.'),
        A('--portal', action='store_true', help='One-shot Nous Portal setup: log in via OAuth, pick a Nous model, set Nous as the inference provider, and opt into the Tool Gateway. Skips the rest of the wizard.'),
    )),
)
