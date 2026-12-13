"""`hermes lsp`: its command paths, in the order its help lists them."""

from hermes.cli.spec import A, C, S, handlers

_lsp = handlers('hermes.cli.commands.lsp')

NODES = (
    C(('lsp',),
      handler=_lsp('report'),
      help='Language Server Protocol management',
      description='Manage the LSP layer that powers post-write semantic diagnostics in write_file/patch.',
      arguments=(
        S(dest='lsp_command'),
    )),
    C(('lsp', 'status'),
      handler=_lsp('report'),
      help='Show LSP service status',
      arguments=(
        A('--json', action='store_true', help='Emit machine-readable JSON'),
    )),
    C(('lsp', 'list'),
      handler=_lsp('report'),
      help='List supported language servers',
      arguments=(
        A('--installed-only', action='store_true', help='Only show servers whose binary is currently available'),
    )),
    C(('lsp', 'install'),
      handler=_lsp('refuse'),
      help='Install a server binary',
      arguments=(
        A('server', help='Server id (e.g. pyright, gopls)'),
    )),
    C(('lsp', 'install-all'),
      handler=_lsp('refuse'),
      help='Install every server with a known auto-install recipe',
      arguments=(
        A('--include-manual', action='store_true', help='Even attempt servers marked manual-install (best effort)'),
    )),
    C(('lsp', 'restart'),
      handler=_lsp('refuse'),
      help='Tear down running LSP clients (next edit re-spawns)'),
    C(('lsp', 'which'),
      handler=_lsp('refuse'),
      help='Print binary path for a server',
      arguments=(
        A('server', help='Server id'),
    )),
)
