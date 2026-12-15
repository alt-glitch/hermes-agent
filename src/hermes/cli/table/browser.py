"""`hermes browser`: its command paths, in the order its help lists them."""

from hermes.cli.spec import SUPPRESS, A, C, S, group_help, handlers

_browser = handlers('hermes.cli.commands.browser')

NODES = (
    C(('browser',),
      handler=group_help('usage_error'),
      help='Real-profile browsing helpers (close a browser locking its profile)',
      description='Helpers for real-profile browsing (browser.use_real_profile). close-profile terminates the browser process tree holding your default profile so Hermes can copy it — DESTRUCTIVE (unsaved tabs in that browser are lost). The agent runs this only after you approve closing the browser.',
      arguments=(
        S(dest='browser_action'),
    )),
    C(('browser', 'close-profile'),
      handler=_browser('close_profile'),
      help="Close the browser locking your real profile (asks nothing — run only with the user's explicit OK; loses unsaved tabs)",
      arguments=(
        A('--browser', help='Override detected default browser (chrome/edge/brave/brave-origin/chromium)'),
    )),
    C(('browser', 'export-signins'),
      handler=_browser('export_signins'),
      help=SUPPRESS,
      arguments=(
        A('--json', action='store_true'),
    )),
)
