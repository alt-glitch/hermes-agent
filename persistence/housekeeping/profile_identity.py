"""Profile identity lifecycle contract.

A profile is an identity inside a store. The store carries that identity in two shapes: the ``agent:<profile>:`` KEY NAMESPACE on session keys (sessions, gateway routing entries, delivery obligations, topic bindings, the route and entry key of API binding and local creation receipts) and OWNER TAGS on rows (``sessions.profile_name``, ``gateway_heartbeats.profile``, ``delivery_obligations.adapter_profile``, the telegram topic tables' ``profile_name``), plus the ``profile`` field of stored origin payloads (session origins, routing payloads, receipt entries). A receipt's ``profile_id`` is the home that minted it and is never rewritten. Renaming a profile rewrites every shape at once; deleting one purges its bookkeeping. A caller working on several stores (the routing home and the profile home, hermes_cli/profile_identity.py:128, :228; gateway/run_profile_reconcile.py:675-720) opens one handle per store and calls the verb on each.

Both verbs are one write transaction:

- Names are stripped. An empty name, or a rekey whose stripped names are equal, returns empty counts without touching the store. The built-in ``default`` profile is not refused here; the callers refuse it first.
- ``rekey_profile`` checks collisions BEFORE any write and fails the whole call with :class:`ProfileIdentityCollision` (a routing entry already stored under the target key in the same routing scope; a topic-mode or topic-binding row already owned by the target name for the same chat or thread). Matching is exact: ``agent:<old>:`` as a literal prefix, owner tags by equality, no case folding.
- ``purge_profile`` hard-deletes routing entries under the namespace, heartbeat rows and topic-mode rows by owner tag, and topic bindings by owner tag OR key namespace; it TERMINALIZES pending delivery obligations (``abandoned``, delivered history untouched) and never touches session rows.
- A facet whose table or column the store lacks (the lazily created telegram topic tables, the delivery ledger and its ``adapter_profile`` column) is skipped: its count is ``None`` and ``as_dict()`` leaves its key out.
"""

from __future__ import annotations

from dataclasses import dataclass, fields
from typing import Optional, Protocol, runtime_checkable

from ..core.errors import Conflict

__all__ = [
    "ProfileIdentityCollision",
    "ProfilePurgeCounts",
    "ProfileRekeyCounts",
    "profile_namespace",
]


def profile_namespace(profile: str) -> str:
    """The key namespace a profile owns: ``agent:<profile>:`` over the stripped name."""
    return f"agent:{(profile or '').strip()}:"


class ProfileIdentityCollision(Conflict, ValueError):
    """A rekey target already holds the identity being moved; ``str`` is the collision text (``profile routing collision in scope ...`` or ``profile identity collision in <table>``)."""

    def __init__(self, new_name: str, message: str) -> None:
        super().__init__("profile", new_name)
        self.args = (message,)


def _present(counts: ProfileRekeyCounts | ProfilePurgeCounts) -> dict[str, int]:
    return {f.name: value for f in fields(counts) if (value := getattr(counts, f.name)) is not None}


@dataclass(frozen=True, slots=True)
class ProfileRekeyCounts:
    """Rows rewritten by one ``rekey_profile`` call; field names are the ``as_dict()`` keys, in the same order, ``None`` for a facet the store lacks."""

    sessions_profile_name: Optional[int] = None
    gateway_heartbeats_profile: Optional[int] = None
    sessions_session_key: Optional[int] = None
    sessions_origin_json: Optional[int] = None
    delivery_obligations_adapter_profile: Optional[int] = None
    delivery_obligations_session_key: Optional[int] = None
    telegram_dm_topic_mode_profile_name: Optional[int] = None
    telegram_dm_topic_bindings_profile_name: Optional[int] = None
    telegram_dm_topic_bindings_session_key: Optional[int] = None
    gateway_routing: Optional[int] = None
    api_binding_receipts: Optional[int] = None
    local_policy_receipts: Optional[int] = None

    def as_dict(self) -> dict[str, int]:
        """The count dict: one key per facet the store has."""
        return _present(self)


@dataclass(frozen=True, slots=True)
class ProfilePurgeCounts:
    """Rows settled by one ``purge_profile`` call; field names are the ``as_dict()`` keys, in the same order, ``None`` for a facet the store lacks."""

    gateway_routing: Optional[int] = None
    gateway_heartbeats: Optional[int] = None
    delivery_obligations: Optional[int] = None
    telegram_dm_topic_mode: Optional[int] = None
    telegram_dm_topic_bindings: Optional[int] = None

    def as_dict(self) -> dict[str, int]:
        """The count dict: one key per facet the store has."""
        return _present(self)


