"""`hermes skin`: its command paths, in the order its help lists them."""

from typing import Annotated

from hermes.cli.spec import A, Args, C, S


class Skin(Args):
    skin_command: Annotated[str | None, S(dest='skin_command')]


class SkinUse(Args):
    name: Annotated[str, A('name', help='Skin name')]


class SkinSet(Args):
    key: Annotated[str, A('key', help='Color key (e.g. ui_tool, ui_accent, background)')]
    value: Annotated[str, A('value', help='Hex color (#rrggbb)')]
    skin: Annotated[str | None, A('--skin', help='Target a specific skin instead of the active one')]


NODES = (
    C(('skin',),
      handler='hermes.cli.commands.skin:main',
      help='List, switch, and tweak skins',
      description='Manage Hermes skins. `set` tweaks one color of the active skin in place.',
      arguments=Skin),
    C(('skin', 'list'),
      handler='hermes.cli.commands.skin:main',
      help='List available skins'),
    C(('skin', 'use'),
      handler='hermes.cli.commands.skin:use',
      help='Switch the active skin',
      arguments=SkinUse),
    C(('skin', 'set'),
      handler='hermes.cli.commands.skin:set_colour',
      help="Set one color of the active skin (e.g. `skin set ui_tool '#00FFFF'`)",
      arguments=SkinSet),
)
