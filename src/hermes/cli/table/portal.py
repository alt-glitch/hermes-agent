"""`hermes portal`: its command paths, in the order its help lists them."""

from hermes.cli.spec import C, S, handlers

_portal = handlers('hermes.cli.commands.portal')

NODES = (
    C(('portal',), handler=_portal('login'),
      help='Set up Nous Portal (login, model pick, Tool Gateway); see also `portal info`',
      description='Run `hermes portal` with no subcommand to log in to Nous Portal and set it up — pick a model, set Nous as your provider, and offer the Tool Gateway (the human-readable alias for `hermes auth add nous --type oauth`, identical to `hermes setup --portal`). Subcommands: login (default), info, open, tools.',
      arguments=(
        S(dest='portal_command'),
    )),
    C(('portal', 'login'), handler=_portal('login'),
      help='Log in to Nous Portal + set it up (default; one-shot onboarding)'),
    C(('portal', 'info'), handler=_portal('info'),
      help='Show Portal auth + Tool Gateway routing summary'),
    C(('portal', 'status'), handler=_portal('info')),
    C(('portal', 'open'), handler=_portal('open_page'),
      help='Open the Portal subscription page in your default browser'),
    C(('portal', 'tools'), handler=_portal('tools'),
      help='List Tool Gateway tools and which are routed via Nous'),
)
