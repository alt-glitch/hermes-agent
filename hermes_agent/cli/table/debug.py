"""`hermes debug` and its subcommands.

Written once from the original argparse tree by scripts/cli/extract_command_table.py; edited by
hand since. One C(...) per command path: its row in the parent's list, the parser's keywords, the
add_argument calls in order (A), the subparsers action at its position (S), set_defaults data and
the handler (LEGACY unless named).
"""

from hermes_agent.cli.spec import A, C, S

NODES = (
    C(('debug',),
      help='Debug tools — upload logs and system info for support',
      formatter='raw_description',
      description="Debug utilities for Hermes Agent. Use 'hermes debug share' to upload an allowlisted debug summary (versions, config key names, error counts; no log text) to a public paste, or 'hermes debug share --nous' to send full redacted logs to private Nous storage.",
      epilog='Examples:\n    hermes debug share              Upload debug report (asks for confirmation)\n    hermes debug share --yes        Skip confirmation (for scripts/CI)\n    hermes debug share --lines 500  Scan/include more log lines\n    hermes debug share --expire 30  Keep dpaste.com fallback pastes for 30 days\n    hermes debug share --local      Print report locally (no upload)\n    hermes debug share --nous --no-redact  Send unredacted logs to Nous storage\n    hermes debug share --nous       Upload to Nous-internal storage (private)\n    hermes debug delete <url>       Delete a previously uploaded paste\n',
      arguments=(
        S(dest='debug_command'),
    )),
    C(('debug', 'share'),
      help='Upload an allowlisted debug summary to a public paste (full logs: --nous)',
      arguments=(
        A('--lines', default=200, type=int, help="Log lines per file: scanned for the public summary's error counts, included verbatim (redacted) with --nous / --local (default: 200)"),
        A('--expire', default=1, type=int, help='dpaste.com fallback retention in days (minimum 1; default: 1). paste.rs pastes are always deleted after 6 hours, but if the upload falls back to dpaste.com the pastes live for this many days and cannot be deleted.'),
        A('--local', action='store_true', help='Print the report locally instead of uploading'),
        A('-y', '--yes', action='store_true', help='Skip the confirmation prompt and upload immediately. Required in non-interactive contexts (scripts/CI); without it, and with no TTY on stdin, the command refuses rather than upload silently.'),
        A('--no-redact', action='store_true', help='Disable secret redaction of the logs sent with --nous or printed with --local (default: redact). The public paste never carries log text, so this flag cannot put logs there.'),
        A('--nous', action='store_true', help='Upload the debug bundle to Nous-internal storage (AWS S3) instead of a public paste service. The bundle is private — viewable only by Nous staff (and allowlisted Discord mods) via a Google-login-gated viewer — and auto-deletes after 14 days. Still force-redacts secrets unless --no-redact is also passed.'),
    )),
    C(('debug', 'delete'),
      help="Delete a paste uploaded by 'hermes debug share'",
      arguments=(
        A('urls', nargs='*', default=[], help='One or more paste URLs to delete (e.g. https://paste.rs/abc123)'),
    )),
)
