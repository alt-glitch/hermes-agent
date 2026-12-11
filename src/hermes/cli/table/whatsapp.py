"""`hermes whatsapp`: its command paths, in the order its help lists them."""

from hermes.cli.spec import A, C

NODES = (
    C(('whatsapp',),
      help='Set up WhatsApp integration',
      description='Configure WhatsApp and pair via QR code',
      arguments=(
        A('--passkey-browser', help='Local Chrome/Edge executable for interactive passkey verification', metavar='EXECUTABLE'),
    )),
)
