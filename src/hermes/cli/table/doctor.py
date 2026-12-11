"""`hermes doctor`: its command paths, in the order its help lists them."""

from hermes.cli.spec import A, C

NODES = (
    C(('doctor',),
      config_free=('fix', 'ack'),
      handler='hermes.cli.commands.doctor:main',
      help='Check configuration and dependencies',
      description='Diagnose issues with Hermes Agent setup',
      arguments=(
        A('--fix', action='store_true', help='Attempt to fix issues automatically'),
        A('--live', action='store_true', help='Opt-in: run one bounded, read-only real-call health probe per configured tool backend (Firecrawl/FAL/browser/MCP/TTS/STT) after the static checks. Makes real network calls.'),
        A('--ack', help='Acknowledge a security advisory by ID and exit. After ack, the advisory will no longer trigger startup banners. Run `hermes doctor` first to see active advisories and their IDs.', metavar='ADVISORY_ID'),
    )),
)
