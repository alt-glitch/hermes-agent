"""`hermes model`: its command paths, in the order its help lists them."""

from typing import Annotated

from hermes.cli.spec import A, Args, C


class Model(Args):
    refresh: Annotated[bool, A('--refresh', action='store_true', help="Wipe the model picker disk cache and re-fetch every provider's live /v1/models list.")]
    portal_url: Annotated[str | None, A('--portal-url', help='Portal base URL for Nous login (default: production portal)')]
    inference_url: Annotated[str | None, A('--inference-url', help='Inference API base URL for Nous login (default: production inference API)')]
    client_id: Annotated[str | None, A('--client-id', help='OAuth client id to use for Nous login (default: hermes-cli)')]
    scope: Annotated[str | None, A('--scope', help='OAuth scope to request for Nous login')]
    no_browser: Annotated[bool, A('--no-browser', action='store_true', help='Do not attempt to open the browser automatically during Nous login')]
    timeout: Annotated[float, A('--timeout', default=15.0, type=float, help='HTTP request timeout in seconds for Nous login (default: 15)')]
    ca_bundle: Annotated[str | None, A('--ca-bundle', help='Path to CA bundle PEM file for Nous TLS verification')]
    insecure: Annotated[bool, A('--insecure', action='store_true', help='Disable TLS verification for Nous login (testing only)')]


NODES = (
    C(('model',),
      handler='hermes.services.setup:model',
      help='Select default model and provider',
      description='Interactively select your inference provider and default model',
      arguments=Model),
)
