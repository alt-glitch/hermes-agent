"""`hermes usage`: its command paths, in the order its help lists them."""

from typing import Annotated

from hermes.cli.spec import A, Args, C


class Usage(Args):
    provider: Annotated[str | None, A('--provider', help='Provider to query (default: the configured model provider)')]
    json: Annotated[bool, A('--json', action='store_true', help='Print one JSON document instead of the human-readable block')]


NODES = (
    C(('usage',),
      handler='hermes.cli.commands.usage:main',
      config_free=True,
      help='Show account rate-limit windows (the /usage block) without starting a session',
      description="Fetch the configured provider's account limits (Codex 5h/weekly windows, plan, banked resets; Anthropic OAuth windows; OpenRouter credits) — the same block the /usage slash command prints — and exit. Exit code 1 when no credential is configured or the fetch fails.",
      arguments=Usage),
)
