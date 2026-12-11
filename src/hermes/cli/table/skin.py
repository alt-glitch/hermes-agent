"""`hermes skin`: its command paths, in the order its help lists them."""

from hermes.cli.spec import A, C, S

NODES = (
    C(('skin',),
      handler='hermes.cli.commands.skin:main',
      help='List, switch, and tweak skins',
      description='Manage Hermes skins. `set` tweaks one color of the active skin in place.',
      arguments=(
        S(dest='skin_command'),
    )),
    C(('skin', 'list'),
      handler='hermes.cli.commands.skin:main',
      help='List available skins'),
    C(('skin', 'use'),
      handler='hermes.cli.commands.skin:main',
      help='Switch the active skin',
      arguments=(
        A('name', help='Skin name'),
    )),
    C(('skin', 'set'),
      handler='hermes.cli.commands.skin:main',
      help="Set one color of the active skin (e.g. `skin set ui_tool '#00FFFF'`)",
      arguments=(
        A('key', help='Color key (e.g. ui_tool, ui_accent, background)'),
        A('value', help='Hex color (#rrggbb)'),
        A('--skin', help='Target a specific skin instead of the active one'),
    )),
)
