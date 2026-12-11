"""`hermes clipboard`: its command paths, in the order its help lists them."""

from hermes.cli.spec import A, C, S

NODES = (
    C(('clipboard',),
      help="Read this machine's clipboard (device-local)",
      description="Read this machine's clipboard with the extractor the CLI and TUI use. Device-local: no gateway, no session store.",
      arguments=(
        S(dest='clipboard_action', required=True),
    )),
    C(('clipboard', 'image'),
      help='Write the clipboard image to a file as PNG',
      description='Write the clipboard image to --out (overwritten). Exit 0: written; 1: no image; 3: no clipboard tool installed; 4: --out not writable (an existing --out is kept on any failure).',
      arguments=(
        A('--out', required=True, help='File to write', metavar='PATH'),
        A('--json', action='store_true', help='Print one JSON object on stdout'),
    )),
)
