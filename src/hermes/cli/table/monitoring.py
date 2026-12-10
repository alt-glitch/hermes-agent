"""`hermes monitoring` and its subcommands.

Written once from the original argparse tree by scripts/cli/extract_command_table.py; edited by
hand since. One C(...) per command path: its row in the parent's list, the parser's keywords, the
add_argument calls in order (A), the subparsers action at its position (S), set_defaults data and
the handler (LEGACY unless named).
"""

from hermes_agent.cli.spec import C, S

NODES = (
    C(('monitoring',),
      help='Inspect gateway monitoring (health & diagnostics export)',
      description='Gateway monitoring: service health metrics plus redacted diagnostics, exported over OTLP to an operator-configured endpoint. Content-free by construction — no prompts, messages, tool args/results, or usage analytics. Configure under monitoring.* in config.yaml.',
      arguments=(
        S(dest='monitoring_action'),
    )),
    C(('monitoring', 'status'),
      help='Show monitoring settings, export state, and redaction posture'),
)
