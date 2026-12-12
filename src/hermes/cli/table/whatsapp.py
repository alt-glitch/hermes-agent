"""Pair the selected profile's WhatsApp Web bridge."""

from typing import Annotated

from hermes.cli.spec import A, Args, C


class WhatsApp(Args):
    passkey_browser: Annotated[str | None, A('--passkey-browser', metavar='EXECUTABLE',
                                           help='Local Chrome/Edge executable for interactive passkey verification')]


NODES = (
    C(('whatsapp',),
      help='Set up WhatsApp integration',
      description='Configure WhatsApp and pair via QR code',
      handler='hermes.cli.commands.whatsapp:main',
      arguments=WhatsApp,
    ),
)
