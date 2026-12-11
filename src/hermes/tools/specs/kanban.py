"""kanban_show, kanban_list, kanban_complete, kanban_block, kanban_schedule, kanban_request_review,
kanban_request_changes, kanban_heartbeat, kanban_comment, kanban_attach, kanban_attach_url, kanban_attachments,
kanban_create, kanban_unblock, kanban_link: the board, for a dispatcher-spawned worker (its own card's lifecycle)
and for a profile that enables the `kanban` toolset (an orchestrator: it also lists and unblocks).

Visibility is `main`'s (`tools/kanban_tools.py`): never for a delegated child; `kanban_list` and `kanban_unblock`
never for a task worker, which must hand off its own card instead. The review handoffs and attachments have no
handler in this build yet: a call says so.
"""

from hermes.core.json import JsonObject
from hermes.tools.registry.types import SurfaceContext, ToolSpec

_M = "hermes.tools.specs.kanban"
_H = "hermes.tools.kanban.handler"
ORCHESTRATOR = frozenset({"kanban_list", "kanban_unblock"})
NOT_BUILT = frozenset(
    {"kanban_request_review", "kanban_request_changes", "kanban_attach", "kanban_attach_url", "kanban_attachments"}
)
ORDER = (
    "kanban_show",
    "kanban_list",
    "kanban_complete",
    "kanban_block",
    "kanban_schedule",
    "kanban_request_review",
    "kanban_request_changes",
    "kanban_heartbeat",
    "kanban_comment",
    "kanban_attach",
    "kanban_attach_url",
    "kanban_attachments",
    "kanban_create",
    "kanban_unblock",
    "kanban_link",
)


def _child(ctx: SurfaceContext) -> bool:
    return bool((ctx.environ.get("HERMES_DELEGATED_CHILD_CONTEXT") or "").strip())


def worker(ctx: SurfaceContext) -> bool:
    """A dispatcher-spawned worker: `HERMES_KANBAN_TASK` names its card."""
    return bool((ctx.environ.get("HERMES_KANBAN_TASK") or "").strip()) and not _child(ctx)


def lifecycle_available(ctx: SurfaceContext) -> bool:
    return not _child(ctx)


def orchestrator_available(ctx: SurfaceContext) -> bool:
    return not _child(ctx) and not worker(ctx)


def specs(s: JsonObject) -> tuple[ToolSpec, ...]:
    def row(name: str) -> ToolSpec:
        gate = "orchestrator_available" if name in ORCHESTRATOR else "lifecycle_available"
        handler = None if name in NOT_BUILT else f"{_H}:{name.removeprefix('kanban_')}"
        schema = s[name]
        if not isinstance(schema, dict):
            raise ValueError(f"kanban.json has no schema object for {name}")
        return ToolSpec(name, "kanban", schema, handler=handler, available=f"{_M}:{gate}")

    return tuple(row(name) for name in ORDER)
