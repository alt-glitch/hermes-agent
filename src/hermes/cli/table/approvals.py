"""`hermes approvals` and its subcommands.

Written once from the original argparse tree by scripts/cli/extract_command_table.py; edited by
hand since. One C(...) per command path: its row in the parent's list, the parser's keywords, the
add_argument calls in order (A), the subparsers action at its position (S), set_defaults data and
the handler (LEGACY unless named).
"""

from hermes_agent.cli.spec import A, C, S

NODES = (
    C(('approvals',),
      help='Approval-prompt tools (mine history into allowlist proposals)',
      description='Tools for the dangerous-command approval system. `hermes approvals suggest` mines past approval decisions from the session database and proposes command_allowlist entries so repeatedly-approved commands stop prompting.',
      arguments=(
        S(dest='approvals_command', metavar='<subcommand>'),
    )),
    C(('approvals', 'suggest'),
      help='Propose command_allowlist entries from past approvals',
      description='Scan the session database for dangerous-classified commands you approved at the prompt, rank the recurring patterns, and print a numbered allowlist proposal. Nothing is written unless --apply is given. Only reviewed routine patterns (docker restart/stop/kill) are ever proposed.',
      arguments=(
        A('--apply', help='Merge the numbered proposals (from a prior run) into command_allowlist in config.yaml', metavar='N[,M...]', dest='apply_indices'),
        A('--json', action='store_true', help='Emit machine-readable JSON instead of human-readable text'),
        A('--days', default=90, type=int, help='How far back to scan session history (default: 90; 0 = all)'),
        A('--min-count', default=2, type=int, help='Minimum approval count for a pattern to be proposed (default: 2)'),
        A('--limit', default=20, type=int, help='Maximum number of proposals to show (default: 20)'),
        A('--db', help='Path to an alternate session database (default: ~/.hermes/state.db)'),
    )),
    C(('approvals', 'test'),
      help='Dry-run the approval verdict for a command (never executes it)',
      description="Evaluate a command against the REAL runtime approval guards — hardline blocklist, user approvals.deny rules, dangerous-pattern detection, allowlist, yolo/off bypass — and print the verdict, the matching rule, and the normalized-command trace, without executing the command, prompting anyone, or persisting anything. Exit codes: 0 allow, 2 ask-approval, 3 deny (hardline, user deny rule, or a command too complex to scan under yolo/off). Tip: use `--` before the command so its own flags aren't parsed: hermes approvals test -- rm -rf ./build",
      arguments=(
        A('--env-type', default='local', help='Terminal backend type to evaluate against (default: local; isolated sandboxes skip the guards; docker does only without host bind mounts)'),
        A('--json', action='store_true', help='Emit machine-readable JSON instead of human-readable text'),
        A('command_words', nargs='...', help='The command to evaluate (prefix with -- to protect its flags)', metavar='command'),
    )),
)
