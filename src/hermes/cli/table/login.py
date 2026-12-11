"""`hermes login`: its command paths, in the order its help lists them."""

from typing import Annotated

from hermes.cli.spec import A, Args, C


class Login(Args):
    provider: Annotated[str | None, A('--provider', help='(deprecated) Provider name; ignored — see `hermes model`')]
    portal_url: Annotated[str | None, A('--portal-url', help='Portal base URL (default: production portal)')]
    inference_url: Annotated[str | None, A('--inference-url', help='Inference API base URL (default: production inference API)')]
    client_id: Annotated[str | None, A('--client-id', help='OAuth client id to use (default: hermes-cli)')]
    scope: Annotated[str | None, A('--scope', help='OAuth scope to request')]
    no_browser: Annotated[bool, A('--no-browser', action='store_true', help='Do not attempt to open the browser automatically')]
    timeout: Annotated[float, A('--timeout', default=15.0, type=float, help='HTTP request timeout in seconds (default: 15)')]
    ca_bundle: Annotated[str | None, A('--ca-bundle', help='Path to CA bundle PEM file for TLS verification')]
    insecure: Annotated[bool, A('--insecure', action='store_true', help='Disable TLS verification (testing only)')]


NODES = (
    C(('login',),
      handler='hermes.cli.commands.auth:login',
      description='Deprecated. Use `hermes auth` to manage credentials, `hermes model` to select a provider, or `hermes setup` for full setup.',
      arguments=Login),
)
