"""The gateway's webhook receiver as the Webhooks page drives it (main's /api/webhooks, hermes_cli/web_routers/ops.py).

Subscriptions live in the profile's `webhook_subscriptions.json`, the store `hermes webhook` writes too; the
receiver reloads it, so a change needs no restart. A route's HMAC secret is never read back: `secret_set` says one
exists, and `webhooks.create` answers the secret once.
"""

from dataclasses import dataclass
from typing import Literal

type WebhookSignature = Literal["generic", "github", "gitlab", "linear"]


@dataclass(frozen=True, slots=True, kw_only=True)
class WebhookRoute:
    name: str
    description: str
    events: tuple[str, ...]
    """Event types it accepts; empty: all."""
    deliver: str
    """Where the reply goes: `log`, a chat platform, `github_comment`."""
    deliver_only: bool
    """Forward the payload to `deliver` without running the agent."""
    prompt: str
    script: str
    skills: tuple[str, ...]
    created_at: str | None
    url: str
    signature: str | None
    """The signature scheme the route is pinned to, as stored; None: any (an older route)."""
    secret_set: bool
    enabled: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class Webhooks:
    enabled: bool
    """The receiver is switched on in config (`platforms.webhook.enabled`)."""
    base_url: str
    subscriptions: tuple[WebhookRoute, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class CreateWebhook:
    name: str
    """Lowercased, spaces to hyphens; then letters, digits, `-` and `_`, starting with a letter or digit."""
    description: str = ""
    events: tuple[str, ...] = ()
    prompt: str = ""
    skills: tuple[str, ...] = ()
    deliver: str = "log"
    deliver_only: bool = False
    deliver_chat_id: str = ""
    script: str = ""
    signature: WebhookSignature | None = None
    """None keeps an existing route's pin (a new route is pinned to `generic`)."""
    secret: str = ""
    """Empty: a new random secret."""


@dataclass(frozen=True, slots=True, kw_only=True)
class CreatedWebhook:
    route: WebhookRoute
    secret: str
    """Shown once; never read back."""


@dataclass(frozen=True, slots=True, kw_only=True)
class WebhookRef:
    name: str


@dataclass(frozen=True, slots=True, kw_only=True)
class ToggleWebhook:
    name: str
    enabled: bool
