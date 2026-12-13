"""`ChildSpec`: what makes a `Session` a delegated child. A leaf module: `session` imports it."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from hermes.model import Route, RouteRequest


@dataclass(frozen=True, slots=True)
class ChildSpec:
    """A child sends the parent's tools[] minus the blocked toolsets, the `subagent` prompt with
    context files and memory skipped, and `overlay` (the child block) after it on every request.
    Its iteration budget is `delegation.max_iterations`, not `agent.max_turns`."""

    parent_id: str                     # `sessions.parent_session_id`
    subagent_id: str                   # `sa-<task>-<8 hex>`
    depth: int                         # 1 for the parent's children
    overlay: str
    surface_platform: str              # the parent's platform: its toolsets decide the child's
    disabled_toolsets: tuple[str, ...]
    max_iterations: int | None
    # left out of tools[] after the surface is built (the bridge's text still counts them, as main's
    # side-agent filter runs after tool_search is rendered)
    dropped_tools: tuple[str, ...] = ("manage_connections",)
    model_config: Mapping[str, Any] = field(default_factory=dict)
    # `delegation.provider` / `base_url`: the child's own route (None: resolved from config as the
    # parent's is); its fallback chain (`delegation.fallback_providers`, or the parent's when unpinned)
    route: Route | None = None
    fallback: tuple[RouteRequest, ...] = ()
    # the child runs as another profile (a delegation backend's profile route): its row lives in that profile's
    # store, where the parent's row does not exist (`model_config._delegate_from` still names the parent)
    foreign: bool = False
