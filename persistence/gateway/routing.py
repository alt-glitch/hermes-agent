"""Gateway routing index, routing peers, orphan repair, never-active pruning and Telegram DM topic state.

The routing index maps a session key to the gateway's ``SessionEntry`` JSON text, partitioned by ``routing_scope`` (the gateway passes its resolved sessions_dir so two stores sharing one database never share routing state). The store keeps the text as given and never interprets it beyond ``$.session_id``: the gateway serializes and parses entries. A store opened on the routing home holds the index every served profile shares; route fences written by ``fence_retired_routes`` and this store's own retirement markers make routing saves skip a retired route.

The peer, origin, orphan and never-active verbs read and stamp the routing columns of the bound store's ``sessions`` rows. Topic rows are keyed by the ROUTED profile (``profile_name``, normalized by :func:`normalize_topic_profile_name`), a row label inside one store, never a store selector; topic tables are created only by the topic storage migration (run by ``enable_topic_mode`` and ``bind_topic``), and reads and cleanups on a store without them answer their empty value, and a topic read that meets a pre-v3 table an upgrade left behind runs the migration and reads again.

Times are epoch-second floats.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Optional, Protocol, runtime_checkable

from ..core.artifacts import SessionArtifacts
from ..core.errors import Conflict
from ..core.identity import JsonValue, SessionId

if TYPE_CHECKING:
    from ..conversation.sessions import SessionRecord

__all__ = [
    "BARE_BILLING_PROVIDERS",
    "END_REASON_SUPERSEDED_BY_REPAIR",
    "ORPHAN_ADOPTION_MAX_GAP_S",
    "PEER_RESET_END_REASONS",
    "TOPIC_SCHEMA_META_KEY",
    "GatewayRuntime",
    "NeverActivePrune",
    "NeverActiveSession",
    "OrphanReport",
    "RecoveredPeerSession",
    "TopicAlreadyLinked",
    "TopicBinding",
    "gateway_runtime",
    "normalize_topic_profile_name",
    "resume_route",
    "route_namespace",
]

#: End reasons that fence peer recovery: a peer row ended with one of these after a candidate's last activity blocks the candidate.
PEER_RESET_END_REASONS: frozenset[str] = frozenset(
    {"session_reset", "session_switch", "idle", "daily", "suspended", "resume_pending_expired"}
)

#: The end reason ``adopt_orphan`` stamps on the retired donor; recovery never treats it as resumable.
END_REASON_SUPERSEDED_BY_REPAIR = "superseded_by_repair"

#: Default contiguity window of orphan adoption, in seconds.
ORPHAN_ADOPTION_MAX_GAP_S = 900.0

#: Billing buckets that are not routable provider identities.
BARE_BILLING_PROVIDERS: frozenset[str] = frozenset({"auto", "custom"})

#: The ``state_meta`` key the topic storage migration sets to ``"3"``.
TOPIC_SCHEMA_META_KEY = "telegram_dm_topic_schema_version"


def route_namespace(session_key: Optional[str]) -> str:
    """The ``<ns>`` slot of an ``agent:<ns>:...`` routing key; ``main`` for a key outside that shape."""
    parts = str(session_key or "").split(":")
    return parts[1] if len(parts) > 2 and parts[0] == "agent" and parts[1] else "main"


def normalize_topic_profile_name(profile_name: Optional[str] = None) -> str:
    """The stripped profile name of a topic row; empty or missing reads ``default``."""
    name = str(profile_name or "").strip()
    return name if name else "default"


class TopicAlreadyLinked(Conflict, ValueError):
    """``bind_topic`` refused: the session is already bound to another (profile, chat, thread)."""

    def __init__(self, session_id: str) -> None:
        super().__init__("topic_binding", session_id)
        self.args = ("session is already linked to another Telegram topic",)


@dataclass(frozen=True, slots=True)
class TopicBinding:
    """One ``telegram_dm_topic_bindings`` row: a (profile, chat, thread) linked to one session. ``managed_mode`` is ``auto`` or ``restored``; ``linked_at`` is the first bind, ``updated_at`` the latest."""

    profile_name: str
    chat_id: str
    thread_id: str
    user_id: str
    session_key: str
    session_id: SessionId
    managed_mode: str
    linked_at: float
    updated_at: float


@dataclass(frozen=True, slots=True)
class RecoveredPeerSession:
    """The row ``latest_session_for_peer`` picked: the full session row and whether it has messages (a non-zero ``message_count`` or any stored message)."""

    session: SessionRecord
    has_messages: bool


@dataclass(frozen=True, slots=True)
class OrphanReport:
    """One message-bearing session without a ``session_key``. ``evidence`` is ``lineage``, ``contiguity`` or empty when no donor was named; ``reason`` says why a row is not adoptable."""

    orphan_id: SessionId
    source: Optional[str]
    message_count: int
    started_at: Optional[float]
    last_active: Optional[float]
    donor_id: Optional[SessionId]
    session_key: Optional[str]
    evidence: str
    adoptable: bool
    reason: str


@dataclass(frozen=True, slots=True)
class NeverActiveSession:
    """One keyed, still-open session with no evidence of a single turn."""

    session_id: SessionId
    session_key: str
    source: Optional[str]
    chat_id: Optional[str]
    chat_type: Optional[str]
    user_id: Optional[str]
    started_at: float


@dataclass(frozen=True, slots=True)
class NeverActivePrune:
    """Outcome of ``prune_never_active``: ``deleted_ids`` are the sorted candidate ids the prune did not keep; ``removed_ids`` are the sorted ids of every session the prune removed, the delegate children its delete cascades to included."""

    sessions_deleted: int
    routing_entries_deleted: int
    sessions_skipped: int
    deleted_ids: tuple[SessionId, ...]
    removed_ids: tuple[SessionId, ...]


@dataclass(frozen=True, slots=True)
class GatewayRuntime:
    """The persisted runtime route of a session as ``gateway_runtime`` projects it; every field ``None`` means nothing is stored and resume uses ambient config."""

    provider: Optional[str] = None
    base_url: Optional[str] = None
    api_mode: Optional[str] = None

    @property
    def is_empty(self) -> bool:
        return self.provider is None and self.base_url is None and self.api_mode is None


_ROUTE_KEYS = ("provider", "base_url", "api_mode")


def _route(members: Mapping[str, JsonValue], *, keep_falsy: bool) -> GatewayRuntime:
    picked = {
        key: value
        for key in _ROUTE_KEYS
        if isinstance(value := members.get(key), str) and (keep_falsy or value)
    }
    return GatewayRuntime(**picked)


def gateway_runtime(
    model_config: Optional[Mapping[str, JsonValue]],
    *,
    billing_provider: Optional[str] = None,
    billing_base_url: Optional[str] = None,
) -> GatewayRuntime:
    """Project the runtime route persisted on a session row.

    A nested ``gateway_runtime`` object with a truthy ``provider`` wins whole (its ``None`` members dropped). Otherwise the truthy top-level ``provider`` / ``base_url`` / ``api_mode``, with ``billing_provider`` (stripped) filling a missing provider unless it is a bare bucket of :data:`BARE_BILLING_PROVIDERS`; a bare ``custom`` bucket with no top-level provider surfaces as ``provider='custom'`` with ``billing_base_url`` when that endpoint is stored. When nothing above is set, a provider-less nested object's non-``None`` members; else the empty route. Members that are not strings read ``None``.
    """
    raw: Mapping[str, JsonValue] = model_config or {}
    nested = raw.get("gateway_runtime")
    runtime = nested if isinstance(nested, Mapping) else None
    if runtime is not None and runtime.get("provider"):
        return _route(runtime, keep_falsy=True)
    top_level: dict[str, JsonValue] = {key: raw.get(key) for key in _ROUTE_KEYS if raw.get(key)}
    provider = (billing_provider or "").strip()
    if provider and provider.lower() not in BARE_BILLING_PROVIDERS:
        top_level.setdefault("provider", provider)
    elif provider.lower() == "custom" and not top_level.get("provider"):
        base_url = (billing_base_url or "").strip()
        if base_url:
            top_level.setdefault("base_url", base_url)
            top_level["provider"] = "custom"
    if top_level:
        return _route(top_level, keep_falsy=False)
    if runtime is None:
        return GatewayRuntime()
    return _route(runtime, keep_falsy=True)


def resume_route(
    model_config: Mapping[str, JsonValue] | str | None,
    *,
    model: Optional[str] = None,
    billing_provider: Optional[str] = None,
    billing_base_url: Optional[str] = None,
) -> tuple[str, GatewayRuntime]:
    """The ``(model, route)`` a resumed session runs, both taken from one record so they always pair.

    ``model`` is the session's model column, the billing record: the first accounted call rewrites it to whatever served it, a turn-scoped fallback included, and touches nothing in ``model_config``. So the model comes from the record the route comes from: a nested ``gateway_runtime`` route's own ``model`` (every route writer stamps it), else the pick in ``model_config.model``. The column is used only where nothing else names a model, plus two legacy cases written with the column: a nested route from before the stamp, and a confirmed runtime lock still naming it. ``billing_provider`` served the column's model, so it never fills the provider of another model. ``model_config`` may be its JSON text; unparsable text reads as empty.
    """
    config: Mapping[str, JsonValue] = {}
    if isinstance(model_config, str):
        try:
            parsed = json.loads(model_config)
        except (TypeError, ValueError):
            parsed = None
        config = parsed if isinstance(parsed, Mapping) else {}
    elif isinstance(model_config, Mapping):
        config = model_config
    column = (model or "").strip()
    picked = str(config.get("model") or "").strip()
    nested, lock = config.get("gateway_runtime"), config.get("browser_model_lock")
    if isinstance(nested, Mapping) and nested.get("provider"):
        chosen = str(nested.get("model") or "").strip() or column or picked
    elif isinstance(lock, Mapping) and lock.get("confirmed") and str(lock.get("model") or "").strip() == column:
        chosen = column or picked
    else:
        chosen = picked or column
    same = chosen == column
    route = gateway_runtime(config, billing_provider=billing_provider if same else None,
                            billing_base_url=billing_base_url if same else None)
    return chosen, route


