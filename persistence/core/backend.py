"""What a backend presents to the assembly.

A backend is assembled over the stores it serves and opens one store handle per profile through ``PersistenceBackend.open(scope)``. The handle carries one named repository attribute per capability, each declared on ``PersistenceStore`` with its protocol, the backend's declared capabilities and the awaitable view ``aio``; no verb takes a scope. The admin doors answer the physical admin capability, or ``AdminUnsupported`` on a backend without it.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from .admin import AdminUnsupported, ProfileRepairAdmin, StoreAdmin
from .aio import AwaitableStore
from .capabilities import PersistenceCapabilities
from .context import ProfileScope
from .health import StorageHealth

if TYPE_CHECKING:
    from persistence.sqlite.authority.admissions import SQLiteAdmissionRepository
    from persistence.sqlite.authority.bindings import SQLiteSessionBindingRepository
    from persistence.sqlite.authority.coordination import SQLiteCoordinationRepository
    from persistence.sqlite.authority.runtime import SQLiteSessionRuntimeRepository
    from persistence.sqlite.conversation.lineage import SQLiteLineageRepository
    from persistence.sqlite.conversation.messages import SQLiteMessageRepository
    from persistence.sqlite.conversation.search import SQLiteSessionSearch
    from persistence.sqlite.conversation.sessions import SQLiteSessionRepository
    from persistence.sqlite.conversation.usage import SQLiteUsageRepository
    from persistence.sqlite.conversation.usage_analytics import SQLiteUsageAnalytics
    from persistence.sqlite.gateway.hosted_room_attachments import SQLiteHostedRoomAttachmentRepository
    from persistence.sqlite.gateway.hosted_room_driver import SQLiteHostedRoomDriverRepository
    from persistence.sqlite.gateway.hosted_room_peers import SQLiteHostedRoomPeerRepository
    from persistence.sqlite.gateway.hosted_room_policy import SQLiteHostedRoomPolicyRepository
    from persistence.sqlite.gateway.hosted_room_replicas import SQLiteHostedRoomReplicaRepository
    from persistence.sqlite.gateway.hosted_rooms import SQLiteHostedRoomRepository
    from persistence.sqlite.gateway.routing import SQLiteRoutingRepository
    from persistence.sqlite.housekeeping.maintenance import SQLiteSessionMaintenance
    from persistence.sqlite.housekeeping.profile_identity import SQLiteProfileIdentityRepository
    from persistence.sqlite.housekeeping.state_meta import SQLiteStateMetaRepository
    from persistence.sqlite.workers.executions import SQLiteWorkerExecutionRepository

__all__ = ["PersistenceBackend", "PersistenceStore"]


@runtime_checkable
class PersistenceStore(Protocol):
    """One store handle bound to one profile: its repositories as named attributes beside these facts."""

    scope: ProfileScope
    read_only: bool
    capabilities: PersistenceCapabilities
    aio: AwaitableStore
    health: StorageHealth
    sessions: SQLiteSessionRepository
    messages: SQLiteMessageRepository
    lineage: SQLiteLineageRepository
    search: SQLiteSessionSearch
    usage: SQLiteUsageRepository
    usage_analytics: SQLiteUsageAnalytics
    admissions: SQLiteAdmissionRepository
    runtime: SQLiteSessionRuntimeRepository
    bindings: SQLiteSessionBindingRepository
    coordination: SQLiteCoordinationRepository
    routing: SQLiteRoutingRepository
    hosted_rooms: SQLiteHostedRoomRepository
    hosted_room_peers: SQLiteHostedRoomPeerRepository
    hosted_room_replicas: SQLiteHostedRoomReplicaRepository
    hosted_room_driver: SQLiteHostedRoomDriverRepository
    hosted_room_policy: SQLiteHostedRoomPolicyRepository
    hosted_room_attachments: SQLiteHostedRoomAttachmentRepository
    worker_executions: SQLiteWorkerExecutionRepository
    maintenance: SQLiteSessionMaintenance
    state_meta: SQLiteStateMetaRepository
    profile_identity: SQLiteProfileIdentityRepository

    def serves_same_store(self, other: PersistenceStore) -> bool:
        """Whether ``other`` serves the same store as this handle, the same generation of it included: a write through
        either is read through the other. False for another profile's store, and once the store was replaced under
        one of the two handles (the older one stays on the generation it held)."""
        ...


@runtime_checkable
class PersistenceBackend(Protocol):
    """One assembled backend over the stores it serves."""

    capabilities: PersistenceCapabilities

    def open(self, scope: ProfileScope) -> PersistenceStore:
        """The store handle bound to ``scope``; opening touches no store, and every repository of the handle acts on that profile only."""
        ...

    def open_store_admin(self, target: ProfileScope | Path, *, read_only: bool = True) -> StoreAdmin | AdminUnsupported:
        """A ``StoreAdmin`` bound to ``target`` when the backend declares ``physical_admin``, else ``AdminUnsupported``."""
        ...

    def open_profile_repair(self, scope: ProfileScope, *, read_only: bool) -> ProfileRepairAdmin | AdminUnsupported:
        """A ``ProfileRepairAdmin`` bound to ``scope`` when the backend declares ``physical_admin``, else ``AdminUnsupported``."""
        ...

    def reopen(self) -> None:
        """Drop every held reference so the next use opens the stores again; a backend not declaring ``reopen_durability`` raises ``CapabilityUnsupported``."""
        ...

    def close(self) -> None:
        """Release everything the backend holds and refuse further use."""
        ...
