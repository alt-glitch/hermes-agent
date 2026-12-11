"""`hermes doctor`: its command paths, in the order its help lists them."""

from typing import Annotated

from hermes.cli.spec import A, Args, C


class Doctor(Args):
    fix: Annotated[bool, A('--fix', action='store_true', help='Attempt to fix issues automatically')]
    live: Annotated[bool, A('--live', action='store_true', help='Opt-in: run one bounded, read-only real-call health probe per configured tool backend (Firecrawl/FAL/browser/MCP/TTS/STT) after the static checks. Makes real network calls.')]
    ack: Annotated[str | None, A('--ack', help='Acknowledge a security advisory by ID and exit. After ack, the advisory will no longer trigger startup banners. Run `hermes doctor` first to see active advisories and their IDs.', metavar='ADVISORY_ID')]


NODES = (
    C(('doctor',),
      config_free=('fix', 'ack'),
      handler='hermes.cli.commands.doctor:main',
      help='Check configuration and dependencies',
      description='Diagnose issues with Hermes Agent setup',
      arguments=Doctor),
)
