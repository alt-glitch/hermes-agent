"""`hermes verify`: its command paths, in the order its help lists them."""

from typing import Annotated

from hermes.cli.spec import A, Args, C, handlers


class Verify(Args):
    path: Annotated[str | None, A('path', nargs='?', help='Project root to verify (default: current directory)')]
    detect_only: Annotated[bool, A('--detect-only', action='store_true', help='Only detect and print the recipe as JSON; run nothing')]
    save: Annotated[bool, A('--save', action='store_true', help='Save the recipe as .hermes/environment.json in the project')]
    skip_start: Annotated[bool, A('--skip-start', action='store_true', help='Run command phases but skip starting the app / readiness poll')]
    phase: Annotated[list[str] | None, A('--phase', action='append', choices=['bootstrap', 'build', 'test', 'start'], help='Run only the given phase(s); repeatable')]
    port: Annotated[int | None, A('--port', type=int, help='Override the port used for the readiness poll')]
    timeout: Annotated[float, A('--timeout', default=600.0, type=float, help='Per-phase timeout in seconds (default: 600)')]
    ready_timeout: Annotated[float, A('--ready-timeout', default=60.0, type=float, help='Readiness poll timeout in seconds (default: 60)')]
    json: Annotated[bool, A('--json', action='store_true', help='Emit a machine-readable JSON result')]


NODES = (
    C(('verify',), handler=handlers('hermes.cli.commands.verify')('main'),
      help="Detect a project's run recipe and smoke-test it",
      description='Detect how the current project is built, tested, and started (or load the saved manifest at .hermes/environment.json), then run a verification pass: bootstrap -> build -> test -> start in background -> poll readiness -> teardown.',
      arguments=Verify),
)
