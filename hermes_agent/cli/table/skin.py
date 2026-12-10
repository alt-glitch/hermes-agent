"""`hermes skin` and its subcommands.

Written once from the original argparse tree by scripts/cli/extract_command_table.py; edited by
hand since. One C(...) per command path: its row in the parent's list, the parser's keywords, the
add_argument calls in order (A), the subparsers action at its position (S), set_defaults data and
the handler (LEGACY unless named).
"""

from hermes_agent.cli.spec import A, C, S

NODES = (
    C(('skin',),
      help='List, switch, and tweak skins',
      description='Manage Hermes skins. `set` tweaks one color of the active skin in place.',
      arguments=(
        S(dest='skin_command'),
    )),
    C(('skin', 'list'),
      help='List available skins'),
    C(('skin', 'use'),
      help='Switch the active skin',
      arguments=(
        A('name', help='Skin name'),
    )),
    C(('skin', 'set'),
      help="Set one color of the active skin (e.g. `skin set ui_tool '#00FFFF'`)",
      arguments=(
        A('key', help='Color key (e.g. ui_tool, ui_accent, background)'),
        A('value', help='Hex color (#rrggbb)'),
        A('--skin', help='Target a specific skin instead of the active one'),
    )),
)
