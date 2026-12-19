"""`hermes journey`: its command paths, in the order its help lists them."""

from typing import Annotated

from hermes.cli.spec import SUPPRESS, A, Args, C, S, handlers

_NODE_HELP = 'Node id (skill name, or a memory id exactly as `journey list` prints it).'


class Show(Args):
    reveal: Annotated[float, A('--reveal', default=1.0, type=float, help='Render the timeline built up to this point (0=oldest, 1=now).', metavar='0..1')]
    play: Annotated[bool, A('--play', action='store_true', help='Animate the build-up over time (Ctrl-C to stop).')]
    fps: Annotated[int, A('--fps', default=12, type=int, help='Animation frames per second for --play (default 12).')]
    width: Annotated[int | None, A('--width', type=int, help='Override render width in columns.')]
    height: Annotated[int | None, A('--height', type=int, help='Override render height in rows.')]
    no_color: Annotated[bool, A('--no-color', action='store_true', help='Disable color output.')]
    force_color: Annotated[bool, A('--force-color', action='store_true', help=SUPPRESS)]
    json: Annotated[bool, A('--json', action='store_true', help='Print the raw graph payload as JSON and exit.')]
    journey_action: Annotated[str | None, S(dest='journey_action')]


class List(Args):
    no_color: Annotated[bool, A('--no-color', action='store_true')]
    force_color: Annotated[bool, A('--force-color', action='store_true', help=SUPPRESS)]


class Delete(Args):
    node: Annotated[str, A('node', help=_NODE_HELP)]
    yes: Annotated[bool, A('-y', '--yes', action='store_true', help='Skip the confirmation prompt.')]


class Edit(Args):
    node: Annotated[str, A('node', help=_NODE_HELP)]


_journey = handlers('hermes.cli.commands.journey')

NODES = (
    C(('journey',), handler=_journey('show'),
      aliases=('learning', 'memory-graph'),
      help='Timeline of learned skills + memories over time',
      description='A terminal rendition of the desktop Star Map / Memory Graph: a timeline bar chart of learned skills and memories over time (oldest at top, newest at bottom) plus a playable constellation scrubber. Mirrors the TUI `/journey` overlay and the desktop panel.',
      arguments=Show),
    C(('journey', 'list'), handler=_journey('list_nodes'),
      help='List node ids (for delete/edit).',
      arguments=List),
    C(('journey', 'delete'), handler=_journey('delete'),
      help='Delete a learned skill (archived) or memory by node id.',
      arguments=Delete),
    C(('journey', 'edit'), handler=_journey('edit'),
      help='Edit a learned skill or memory by node id in $EDITOR.',
      arguments=Edit),
)
