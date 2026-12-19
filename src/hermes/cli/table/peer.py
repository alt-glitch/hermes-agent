"""`hermes peer`: its command paths, in the order its help lists them."""

from typing import Annotated

from hermes.cli.spec import A, Args, C, S, handlers

_TARGET = '<peer> or <peer>/<agent> (named profile on a multiplexed peer)'


class Peer(Args):
    peer_action: Annotated[str | None, S(dest='peer_action')]


class Add(Args):
    name: Annotated[str, A('name', help='Peer name (lowercase slug, e.g. spark, homelab)')]
    url: Annotated[str, A('--url', required=True, help='Peer gateway base URL, e.g. http://spark.lan:8377')]
    key: Annotated[str, A('--key', default='', help="The peer's API_SERVER_KEY (stored in ~/.hermes/.env)")]
    note: Annotated[str, A('--note', default='', help='Optional description')]


class Remove(Args):
    name: Annotated[str, A('name', help='Peer name')]


class Dm(Args):
    target: Annotated[str, A('target', help=_TARGET)]
    message: Annotated[str | None, A('message', nargs='?', help='Message text (or stdin)')]
    json: Annotated[bool, A('--json', action='store_true', help='Emit a JSON result')]


class Run(Args):
    target: Annotated[str, A('target', help=_TARGET)]
    message: Annotated[str | None, A('message', nargs='?', help='Message text (or stdin)')]
    idempotency_key: Annotated[str | None, A('--idempotency-key', help='Stable retry key (generated when omitted)')]
    json: Annotated[bool, A('--json', action='store_true', help='Emit a JSON result')]


class RunRef(Args):
    target: Annotated[str, A('target', help=_TARGET)]
    run_id: Annotated[str, A('run_id', help="Run ID returned by 'hermes peer run'")]
    json: Annotated[bool, A('--json', action='store_true', help='Emit a JSON result')]


_peer = handlers('hermes.cli.commands.peer')

NODES = (
    C(('peer',),
      help='Bot-to-bot DMs across machines (peer Hermes gateways)',
      formatter='raw_description',
      description='Register other Hermes gateways as peers and message their agents. \'hermes peer dm <peer>[/<agent>] "..."\' delivers into the remote agent\'s canonical Bot Chat over the peer\'s API server and prints the reply — the cross-machine twin of \'hermes -p <bot> chat\'. The peer must run the api_server platform; its API_SERVER_KEY is stored locally as a credential in ~/.hermes/.env.',
      epilog='Examples:\n  hermes peer add spark --url http://spark.lan:8377 --key <API_SERVER_KEY>\n  hermes peer list\n  hermes peer dm spark "Message from 🤖 dixie (@dixie): disk status?"\n  hermes peer dm spark/researcher "..."   # named profile on a multiplexed peer\n  hermes peer run spark --idempotency-key ticket-123 < long-task.txt\n  hermes peer status spark run_abc123\n  hermes peer stop spark run_abc123\n  hermes peer remove spark\n\nExit codes: 0 ok, 1 delivery/peer error, 2 usage error.',
      handler=_peer('listing'),
      arguments=Peer),
    C(('peer', 'add'), handler=_peer('add'),
      aliases=('set',),
      help='Register (or update) a peer gateway',
      arguments=Add),
    C(('peer', 'list'), handler=_peer('listing'),
      aliases=('ls',),
      help='List registered peers'),
    C(('peer', 'remove'), handler=_peer('remove'),
      aliases=('rm',),
      help='Remove a peer',
      arguments=Remove),
    C(('peer', 'dm'), handler=_peer('dm'),
      help='Message an agent on a peer gateway and print its reply',
      arguments=Dm),
    C(('peer', 'run'), handler=_peer('run'),
      help='Start a long peer turn asynchronously and return its run ID',
      arguments=Run),
    C(('peer', 'status'), handler=_peer('status'),
      help='Read the status and final output of an asynchronous peer run',
      arguments=RunRef),
    C(('peer', 'stop'), handler=_peer('stop'),
      help='Stop one asynchronous peer run without affecting another turn',
      arguments=RunRef),
)
