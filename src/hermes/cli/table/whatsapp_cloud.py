"""`hermes whatsapp-cloud`: its command paths, in the order its help lists them."""

from hermes.cli.spec import C

NODES = (
    C(('whatsapp-cloud',),
      handler='hermes.cli.commands.whatsapp_cloud:main',
      help='Set up WhatsApp Business Cloud API integration',
      description='Configure the official Meta WhatsApp Business Cloud API adapter (Business account required, public webhook URL required). Distinct from `hermes whatsapp` which sets up the Baileys bridge for personal accounts.'),
)
