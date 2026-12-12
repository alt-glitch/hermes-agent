"""The authenticated connector's reply address travels with the message, never a chat-id cache."""

from dataclasses import dataclass

from hermes.gateway.types import ChatRef


@dataclass(frozen=True, slots=True, kw_only=True)
class RelayChat(ChatRef):
    # The connector's stamp controls egress even when a local rule runs the message elsewhere.
    relay_profile: str | None
    relay_user: str
    relay_owner: str
    relay_binding: str


class Unserved(Exception):
    """Do not acknowledge a buffered event whose profile is absent or no longer ours."""
