"""An operator grants one memory edit against the complete entries displayed for review."""

from collections.abc import Mapping

from hermes.tools.approval import Policy, visible
from hermes.tools.knowledge import pending
from hermes.tools.knowledge.memory.edits import Change, Refusal
from hermes.tools.questions.types import Approval, ApprovalReply
from hermes.tools.registry.types import ToolContext

_DESTRUCTIVE = ("remove", "patch", "replace")
UNPINNED = ("This destructive pending write predates entry pinning and cannot be verified; nothing was applied. "
             "Reject it and recreate the change.")
_BACKGROUND_FAILURE = ("Background review may not delete memory entries ('patch'/'remove', including in a "
                       "batch); 'add' is still available.")


def operations(payload: Mapping[str, object]) -> list[Mapping[str, object]]:
    if payload.get("action") != "batch":
        return [payload]
    ops = payload.get("operations")
    return [op for op in ops if isinstance(op, dict)] if isinstance(ops, list) else []


def matches(payload: Mapping[str, object]) -> list[str]:
    return [entry if isinstance(entry := op.get("matched_entry"), str) else ""
            for op in operations(payload) if op.get("action") in _DESTRUCTIVE]


def legacy_operation(op: Mapping[str, object]) -> Mapping[str, object]:
    """Only replay can translate an old whole-entry replacement into a full-span patch."""
    if op.get("action") == "replace":
        return {**op, "action": "patch", "old_text": op["matched_entry"]}
    return op


def pin(payload: Mapping[str, object], change: Change) -> dict[str, object]:
    """The pure edit already matched each entry after the preceding edits in this batch."""
    if payload.get("action") != "batch":
        previous = change.fields.get("patched_entry_before") or change.fields.get("removed_entry")
        return {**payload, "matched_entry": previous} if previous else dict(payload)
    previous_by_op = {**change.fields.get("removed_entries", {}), **change.fields.get("patched_entries", {})}
    ops = [{**op, "matched_entry": previous_by_op[n]} if n in previous_by_op else dict(op)
           for n, op in enumerate(operations(payload), 1)]
    return {**payload, "operations": ops}


def verify(payload: Mapping[str, object], change: Change) -> Refusal | None:
    expected = matches(payload)
    if not all(expected):
        return Refusal(UNPINNED)
    if matches(pin(payload, change)) != expected:
        return Refusal("A memory entry changed since review. Nothing was applied. Reject and recreate the change.")
    return None


def _describe(op: Mapping[str, object]) -> str:
    action = op.get("action")
    if action in _DESTRUCTIVE and not op.get("matched_entry"):
        return f"{action}: unpinned legacy target — reject and recreate before approving"
    if action == "remove":
        return f"remove entry: {op.get('matched_entry')}"
    new = op.get("content") or op.get("new_text") or ""
    if action == "patch":
        return f"patch entry: {op.get('matched_entry')}\nspan {op.get('old_text')!r} becomes {new!r}"
    if action == "replace":
        return f"replace entire entry: {op.get('matched_entry')}\nwith {new!r}"
    if action == "add":
        return f"add: {new!r}"
    return "Unknown memory operation. Reject and recreate the proposal."


def details(payload: Mapping[str, object]) -> str:
    """Show all operations in order, including the last one in a long staged batch."""
    return visible("\n".join(_describe(op) for op in operations(payload)))


def authorize(ctx: ToolContext, payload: Mapping[str, object]) -> Refusal | dict[str, object] | None:
    """Ask once outside the file lock. Without a human answer, stage the proposal for later."""
    automatic = ctx.state.reviewed_skills is not None
    consolidation = automatic and bool(matches(payload))
    action = payload.get("action")
    label = "user profile" if payload.get("target") == "user" else "memory"
    detail = details(payload)
    title = f"Review changes to {label}"
    policy = Policy.read(ctx.config, ctx.environ, platform=ctx.approvals_platform, oneshot=ctx.oneshot)
    ctx.check_profile()
    if not automatic and not policy.unattended and ctx.ask is not None:
        try:
            reply = ctx.ask(Approval(title=title, detail=detail, choices=("once", "deny"),
                                     timeout=float(policy.timeout)))
        except (OSError, RuntimeError):
            reply = None
        ctx.cancel.check()
        ctx.check_profile()
        if isinstance(reply, ApprovalReply):
            if reply.decision == "once":
                return None
            return Refusal("Memory write denied by user. The change was not saved.")
    try:
        key = pending.stage(ctx, "memory", payload, title)
    except (ValueError, TypeError, RecursionError, OSError):
        return Refusal(_BACKGROUND_FAILURE if consolidation else "Could not stage the memory write. Nothing was saved.")
    if consolidation:
        return {"success": True, "staged": True, "proposal_staged": True, "pending_id": key,
                "message": ("Background review may not delete memory entries unattended. The proposed "
                            f"{action} was staged for your approval — review it with /memory pending "
                            "(approve to apply, discard to drop).")}
    return {"success": True, "staged": True, "pending_id": key, "message": pending.staged_message(ctx, "memory")}
