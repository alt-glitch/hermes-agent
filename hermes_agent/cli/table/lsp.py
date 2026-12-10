"""`hermes lsp` and its subcommands.

Written once from the original argparse tree by scripts/cli/extract_command_table.py; edited by
hand since. One C(...) per command path: its row in the parent's list, the parser's keywords, the
add_argument calls in order (A), the subparsers action at its position (S), set_defaults data and
the handler (LEGACY unless named).
"""

from hermes_agent.cli.spec import A, C, S

NODES = (
    C(('lsp',),
      help='Language Server Protocol management',
      description='Manage the LSP layer that powers post-write semantic diagnostics in write_file/patch.',
      arguments=(
        S(dest='lsp_command'),
    )),
    C(('lsp', 'status'),
      help='Show LSP service status',
      arguments=(
        A('--json', action='store_true', help='Emit machine-readable JSON'),
    )),
    C(('lsp', 'list'),
      help='List supported language servers',
      arguments=(
        A('--installed-only', action='store_true', help='Only show servers whose binary is currently available'),
    )),
    C(('lsp', 'install'),
      help='Install a server binary',
      arguments=(
        A('server', help='Server id (e.g. pyright, gopls)'),
    )),
    C(('lsp', 'install-all'),
      help='Install every server with a known auto-install recipe',
      arguments=(
        A('--include-manual', action='store_true', help='Even attempt servers marked manual-install (best effort)'),
    )),
    C(('lsp', 'restart'),
      help='Tear down running LSP clients (next edit re-spawns)'),
    C(('lsp', 'which'),
      help='Print binary path for a server',
      arguments=(
        A('server', help='Server id'),
    )),
)
