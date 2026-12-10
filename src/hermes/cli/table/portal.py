"""`hermes portal` and its subcommands.

Written once from the original argparse tree by scripts/cli/extract_command_table.py; edited by
hand since. One C(...) per command path: its row in the parent's list, the parser's keywords, the
add_argument calls in order (A), the subparsers action at its position (S), set_defaults data and
the handler (LEGACY unless named).
"""

from hermes_agent.cli.spec import C, S

NODES = (
    C(('portal',),
      help='Set up Nous Portal (login, model pick, Tool Gateway); see also `portal info`',
      description='Run `hermes portal` with no subcommand to log in to Nous Portal and set it up — pick a model, set Nous as your provider, and offer the Tool Gateway (the human-readable alias for `hermes auth add nous --type oauth`, identical to `hermes setup --portal`). Subcommands: login (default), info, open, tools.',
      arguments=(
        S(dest='portal_command'),
    )),
    C(('portal', 'login'),
      help='Log in to Nous Portal + set it up (default; one-shot onboarding)'),
    C(('portal', 'info'),
      help='Show Portal auth + Tool Gateway routing summary'),
    C(('portal', 'status')),
    C(('portal', 'open'),
      help='Open the Portal subscription page in your default browser'),
    C(('portal', 'tools'),
      help='List Tool Gateway tools and which are routed via Nous'),
)
