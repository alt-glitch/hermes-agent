"""`hermes peer` and its subcommands.

Written once from the original argparse tree by scripts/cli/extract_command_table.py; edited by
hand since. One C(...) per command path: its row in the parent's list, the parser's keywords, the
add_argument calls in order (A), the subparsers action at its position (S), set_defaults data and
the handler (LEGACY unless named).
"""

from hermes_agent.cli.spec import A, C, S

NODES = (
    C(('peer',),
      help='Bot-to-bot DMs across machines (peer Hermes gateways)',
      formatter='raw_description',
      description='Register other Hermes gateways as peers and message their agents. \'hermes peer dm <peer>[/<agent>] "..."\' delivers into the remote agent\'s canonical Bot Chat over the peer\'s API server and prints the reply — the cross-machine twin of \'hermes -p <bot> chat\'. The peer must run the api_server platform; its API_SERVER_KEY is stored locally as a credential in ~/.hermes/.env.',
      epilog='Examples:\n  hermes peer add spark --url http://spark.lan:8377 --key <API_SERVER_KEY>\n  hermes peer list\n  hermes peer dm spark "Message from 🤖 dixie (@dixie): disk status?"\n  hermes peer dm spark/researcher "..."   # named profile on a multiplexed peer\n  hermes peer run spark --idempotency-key ticket-123 < long-task.txt\n  hermes peer status spark run_abc123\n  hermes peer stop spark run_abc123\n  hermes peer remove spark\n\nExit codes: 0 ok, 1 delivery/peer error, 2 usage error.',
      arguments=(
        S(dest='peer_action'),
    )),
    C(('peer', 'add'),
      aliases=('set',),
      help='Register (or update) a peer gateway',
      arguments=(
        A('name', help='Peer name (lowercase slug, e.g. spark, homelab)'),
        A('--url', required=True, help='Peer gateway base URL, e.g. http://spark.lan:8377'),
        A('--key', default='', help="The peer's API_SERVER_KEY (stored in ~/.hermes/.env)"),
        A('--note', default='', help='Optional description'),
    )),
    C(('peer', 'list'),
      aliases=('ls',),
      help='List registered peers'),
    C(('peer', 'remove'),
      aliases=('rm',),
      help='Remove a peer',
      arguments=(
        A('name', help='Peer name'),
    )),
    C(('peer', 'dm'),
      help='Message an agent on a peer gateway and print its reply',
      arguments=(
        A('target', help='<peer> or <peer>/<agent> (named profile on a multiplexed peer)'),
        A('message', nargs='?', help='Message text (or stdin)'),
        A('--json', action='store_true', help='Emit a JSON result'),
    )),
    C(('peer', 'run'),
      help='Start a long peer turn asynchronously and return its run ID',
      arguments=(
        A('target', help='<peer> or <peer>/<agent> (named profile on a multiplexed peer)'),
        A('message', nargs='?', help='Message text (or stdin)'),
        A('--idempotency-key', help='Stable retry key (generated when omitted)'),
        A('--json', action='store_true', help='Emit a JSON result'),
    )),
    C(('peer', 'status'),
      help='Read the status and final output of an asynchronous peer run',
      arguments=(
        A('target', help='<peer> or <peer>/<agent> (named profile on a multiplexed peer)'),
        A('run_id', help="Run ID returned by 'hermes peer run'"),
        A('--json', action='store_true', help='Emit a JSON result'),
    )),
    C(('peer', 'stop'),
      help='Stop one asynchronous peer run without affecting another turn',
      arguments=(
        A('target', help='<peer> or <peer>/<agent> (named profile on a multiplexed peer)'),
        A('run_id', help="Run ID returned by 'hermes peer run'"),
        A('--json', action='store_true', help='Emit a JSON result'),
    )),
)
