"""`hermes hooks` and its subcommands.

Written once from the original argparse tree by scripts/cli/extract_command_table.py; edited by
hand since. One C(...) per command path: its row in the parent's list, the parser's keywords, the
add_argument calls in order (A), the subparsers action at its position (S), set_defaults data and
the handler (LEGACY unless named).
"""

from hermes_agent.cli.spec import A, C, S

NODES = (
    C(('hooks',),
      help='Inspect and manage shell-script hooks',
      description='Inspect shell-script hooks declared in ~/.hermes/config.yaml, test them against synthetic payloads, and manage the first-use consent allowlist at ~/.hermes/shell-hooks-allowlist.json.',
      arguments=(
        S(dest='hooks_action'),
    )),
    C(('hooks', 'list'),
      aliases=('ls',),
      help='List configured hooks with matcher, timeout, and consent status'),
    C(('hooks', 'test'),
      help='Fire every hook matching <event> against a synthetic payload',
      arguments=(
        A('event', help='Hook event name (e.g. pre_tool_call, pre_llm_call, subagent_stop)'),
        A('--for-tool', help='Only fire hooks whose matcher matches this tool name (used for pre_tool_call / post_tool_call)'),
        A('--payload-file', help='Path to a JSON file whose contents are merged into the synthetic payload before execution'),
    )),
    C(('hooks', 'revoke'),
      aliases=('remove', 'rm'),
      help="Remove a command's allowlist entries (a running gateway drops it within about 30 seconds)",
      arguments=(
        A('command', help='The exact command string to revoke (as declared in config.yaml)'),
    )),
    C(('hooks', 'doctor'),
      help='Check each configured hook: exec bit, allowlist, mtime drift, JSON validity, and synthetic run timing'),
)
