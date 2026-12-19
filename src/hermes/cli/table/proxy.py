"""`hermes proxy`: its command paths, in the order its help lists them."""

from typing import Annotated

from hermes.cli.spec import A, Args, C, S, handlers


class Proxy(Args):
    proxy_command: Annotated[str | None, S(dest='proxy_command')]


class Start(Args):
    provider: Annotated[str, A('--provider', default='nous', help='Upstream provider: nous or xai (default: nous). See `hermes proxy providers`.')]
    host: Annotated[str | None, A('--host', help='Bind address (default: 127.0.0.1). Use 0.0.0.0 to expose on LAN.')]
    port: Annotated[int | None, A('--port', type=int, help='Bind port (default: 8645)')]


_proxy = handlers('hermes.cli.commands.proxy')

NODES = (
    C(('proxy',), handler=_proxy('usage'),
      help='Local OpenAI-compatible proxy to OAuth providers',
      description='Run a local HTTP server that forwards OpenAI-compatible requests to an OAuth-authenticated provider (e.g. Nous Portal). External apps can point at the proxy with any bearer token; the proxy attaches your real credentials.',
      arguments=Proxy),
    C(('proxy', 'start'), handler=_proxy('start'),
      help='Run the proxy in the foreground',
      arguments=Start),
    C(('proxy', 'status'), handler=_proxy('status'),
      help='Show which proxy upstreams are ready'),
    C(('proxy', 'providers'), handler=_proxy('providers'),
      help='List available proxy upstream providers'),
)
