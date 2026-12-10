"""`hermes proxy`: its command paths, in the order its help lists them."""

from hermes.cli.spec import A, C, S

NODES = (
    C(('proxy',),
      help='Local OpenAI-compatible proxy to OAuth providers',
      description='Run a local HTTP server that forwards OpenAI-compatible requests to an OAuth-authenticated provider (e.g. Nous Portal). External apps can point at the proxy with any bearer token; the proxy attaches your real credentials.',
      arguments=(
        S(dest='proxy_command'),
    )),
    C(('proxy', 'start'),
      help='Run the proxy in the foreground',
      arguments=(
        A('--provider', default='nous', help='Upstream provider: nous or xai (default: nous). See `hermes proxy providers`.'),
        A('--host', help='Bind address (default: 127.0.0.1). Use 0.0.0.0 to expose on LAN.'),
        A('--port', type=int, help='Bind port (default: 8645)'),
    )),
    C(('proxy', 'status'),
      help='Show which proxy upstreams are ready'),
    C(('proxy', 'providers'),
      help='List available proxy upstream providers'),
)
