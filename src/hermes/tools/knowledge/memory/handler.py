"""The `memory` tool.

Every write locks the store file, re-reads it, applies the operation to what is on disk now and
replaces the file atomically, so another session's write since this one's prompt was built is
never lost. A file that exists but cannot be read refuses the write instead of reading as empty.
"""

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path

from hermes.core import fs, scalars
from hermes.core.config.store import Config, ConfigStore, Unreadable
from hermes.tools.knowledge import pending
from hermes.tools.knowledge.memory import approval, edits, store_file
from hermes.tools.knowledge.memory.edits import Change, Refusal
from hermes.tools.registry.dispatch import tool_error
from hermes.tools.registry.types import ToolContext

_FILES = {"memory": "MEMORY.md", "user": "USER.md"}
_LIMITS = {"memory": ("memory.memory_char_limit", 2200), "user": ("memory.user_char_limit", 1375)}
_ENABLED = {"memory": "memory.memory_enabled", "user": "memory.user_profile_enabled"}
# Failed consolidations (no match, over budget) allowed per turn before the result tells the model
# to stop: a save that keeps failing must not eat the turn and starve the user's reply.
_MAX_FAILURES_PER_TURN = 3
_FAILURES_KEY = "memory.failures"
_MAX_ERROR_CHARS = 2048
_REPLACE_REMOVED = ("'replace' is not available; use 'patch'. old_text is the exact span to change and content is its "
                    "new text; the rest of the entry is kept. To rewrite a whole entry, set old_text to the whole "
                    "entry. Nothing was written.")

Edit = Callable[[list[str], int], Change | Refusal]


def char_limit(config: Config, target: str) -> int:
    """The char limit of the `memory` or `user` store under *config*."""
    key, default = _LIMITS[target]
    return scalars.parse_int(config.get(key), default)


@dataclass(frozen=True, slots=True)
class _Store:
    target: str
    ctx: ToolContext
    approved: Mapping[str, object] | None = None

    @property
    def filename(self) -> str:
        return _FILES[self.target]

    @property
    def limit(self) -> int:
        return char_limit(self.ctx.config, self.target)

    def enabled(self) -> bool:
        return scalars.parse_bool(self.ctx.config.get(_ENABLED[self.target]), True)

    def path(self, *, create: bool = False) -> Path:
        directory = self.ctx.home.mkdir("memories") if create else self.ctx.home.path / "memories"
        return directory / self.filename


def memory(args: Mapping[str, object], ctx: ToolContext) -> str:
    """One store per call: the `operations` batch, or the flat single-op shape older transcripts
    replay (`action`, `content` or its alias `new_text`, `old_text`)."""
    return _run(args, ctx, approved=None)


def replay(payload: Mapping[str, object], ctx: ToolContext) -> str:
    """Only the review handler enters here. Model-supplied fields can never grant approval."""
    if (payload.get("action") == "batch") != bool(payload.get("operations")):
        return _invalid("Invalid pending memory operation.")
    if not all(approval.matches(payload)):
        return _invalid(approval.UNPINNED)
    if payload.get("action") == "batch":
        ops = payload.get("operations")
        if not isinstance(ops, list) or not all(isinstance(op, dict) for op in ops):
            return _invalid("Invalid pending memory batch.")
        args = {**payload, "operations": [approval.legacy_operation(op) for op in ops]}
    else:
        args = approval.legacy_operation(payload)
    return _run(args, ctx, approved=payload)


def _run(args: Mapping[str, object], ctx: ToolContext, *, approved: Mapping[str, object] | None) -> str:
    if not any(_Store(t, ctx).enabled() for t in _FILES):
        return _invalid("Memory is not available. It may be disabled in config or this environment.")
    target, operations, action = args.get("target"), args.get("operations"), args.get("action")
    if (refused := _target_refusal(target, operations, ctx)) is not None:
        return refused
    store = _Store(str(target), ctx, approved)
    if operations:
        return _batch(store, operations)
    if not action:
        return _invalid("Missing required parameter: 'operations', a list of {action: add/patch/remove, content?, "
                        "old_text?} changes; a single change is a one-item list.")
    return _single(store, action, args.get("content") or args.get("new_text"), args.get("old_text"))


def _invalid(message: str) -> str:
    return tool_error(message, success=False)


def _target_refusal(target: object, operations: object, ctx: ToolContext) -> str | None:
    """These bodies are ASCII-escaped JSON, as the model has always read them."""
    if target is None:
        return json.dumps({"success": False, "error": (
            "Missing required target. Retry with target='memory' or target='user' at the top level. For a batch, "
            "remove target from every operation; use separate calls for different stores. Nothing was written or "
            "staged.")})
    if not isinstance(target, str) or target not in _FILES:
        error = f"Invalid memory target '{target}'. Use 'memory' or 'user'."
        if len(error) > _MAX_ERROR_CHARS:
            error = error[:_MAX_ERROR_CHARS] + "… [truncated]"
        return json.dumps({"success": False, "error": error})
    for n, op in enumerate(operations if isinstance(operations, list) else [], 1):
        # A nested target equal to the call's is redundant, not wrong; a different one asks for
        # two stores in one call.
        if isinstance(op, dict) and op.get("target") not in (None, target):
            return json.dumps({"success": False, "error": (
                f"Operation {n} names a different target than the one at the top level. One call writes one store: "
                "retry with separate calls for different stores. Nothing was written or staged.")})
    if _Store(target, ctx).enabled():
        return None
    return json.dumps({"success": False, "error": f"Built-in {_FILES[target]} writes are disabled in memory config.",
                       "target": target})


def _batch(store: _Store, operations: object) -> str:
    if not isinstance(operations, list):
        return _invalid("operations must be a list of {action, content?, old_text?} objects.")
    ops = [op if isinstance(op, dict) else {} for op in operations]
    if any(op.get("action") == "replace" for op in ops):
        return _invalid(_REPLACE_REMOVED)
    for n, op in enumerate(ops, 1):
        # Screened before the lock: one poisoned entry refuses the whole batch.
        text = op.get("content") or op.get("new_text")
        if op.get("action") == "add" and text and (blocked := edits.threat(str(text))):
            return _answer(Refusal(f"Operation {n}: {blocked}"))
    payload = {"action": "batch", "target": store.target, "operations": ops}
    return _commit(store, partial(edits.batch, ops=ops, filename=store.filename), payload)


def _single(store: _Store, action: object, content: object, old_text: object) -> str:
    if action == "replace":
        return _invalid(_REPLACE_REMOVED)
    if not isinstance(action, str) or action not in ("add", "patch", "remove"):
        return _invalid(f"Unknown action '{action}'. Use: add, patch, remove")
    if action == "add" and not content:
        return _invalid("Content is required for 'add' action.")
    if action != "add" and not old_text:
        return _missing_old_text(store, action)
    if action == "patch" and not content:
        return _invalid("content (the new text for the old_text span) is required for 'patch' action. "
                        f"{edits.PATCH_DROP_HINT}")
    payload = {"action": action, "target": store.target, "content": content, "old_text": old_text}
    if action == "add":
        content = str(content).strip()
        refusal = None if content else Refusal("Content cannot be empty.")
        refusal = refusal or (Refusal(blocked) if (blocked := edits.threat(content)) else None)
        # Appending never clobbers foreign text, so an oversized entry does not block an add.
        return _answer(refusal) if refusal else _commit(store, partial(edits.add, content=content), payload,
                                                          drift_guard=False)
    if not str(old_text).strip():
        return _answer(Refusal("old_text cannot be empty."))
    if action == "remove":
        return _commit(store, partial(edits.remove, old_text=str(old_text).strip()), payload)
    if not str(content).strip():
        return _answer(Refusal(f"new_text cannot be empty. {edits.PATCH_DROP_HINT}"))
    return _commit(store, partial(edits.patch, old_text=str(old_text), new_text=str(content)), payload)


def _missing_old_text(store: _Store, action: str) -> str:
    """Recoverable: the inventory comes back with the instruction to retry."""
    try:
        entries = store_file.entries(store_file.read_raw(store.path()))
    except store_file.Unreadable:
        entries = []
    return json.dumps({
        "success": False,
        "error": (f"'{action}' needs old_text -- a short unique substring of the entry to {action}. None was "
                  f"provided. Reissue the {action} with old_text set to part of one of the current_entries below."),
        "current_entries": entries, "usage": edits.usage(entries, store.limit)}, ensure_ascii=False)


def _answer(result: Refusal | Mapping[str, object]) -> str:
    return json.dumps(result.body() if isinstance(result, Refusal) else result, ensure_ascii=False)


def _commit(store: _Store, edit: Edit, payload: Mapping[str, object], *, drift_guard: bool = True) -> str:
    """Lock, re-read, apply *edit* to the entries on disk now, save. With *drift_guard*, the result
    passes `guard` first."""
    ctx = store.ctx
    ctx.check_profile()
    grant = store.approved
    if grant is None and (pending.requires_review(ctx, "memory") or (
            ctx.state.reviewed_skills is not None and approval.matches(payload))):
        try:
            preview = edit(store_file.entries(store_file.read_raw(store.path())), store.limit)
        except store_file.Unreadable:
            return _invalid("Memory could not be read for review. Nothing was changed.")
        if isinstance(preview, Refusal):
            return _answer(preview)
        grant = approval.pin(payload, preview)
        if (decision := approval.authorize(ctx, grant)) is not None:
            return _answer(decision)
    ctx.check_profile()
    path = store.path(create=True)
    with fs.FileLock.beside(path):
        ctx.check_profile()
        if grant is not None:
            try:
                current = ConfigStore(ctx.home.path).load(lookup=ctx.environ.get)
            except (OSError, ValueError, Unreadable):
                return _invalid("Could not recheck memory settings. Nothing was changed.")
            store = replace(store, ctx=replace(ctx, config=current))
            if not store.enabled():
                return _invalid(f"Built-in {store.filename} writes are disabled in memory config.")
        try:
            raw = store_file.read_raw(path)
        except store_file.Unreadable:
            return _answer(Refusal(
                f"Refusing to write {path.name}: the file exists on disk but could not be read right now (temporarily "
                "locked by another program, a permission change, invalid/corrupt text encoding, or a filesystem "
                "error). Treating an unreadable file as empty and saving would wipe existing memory, so the write is "
                "refused. Nothing was changed — retry in a moment."))
        before, limit = store_file.entries(raw), store.limit
        result = edit(before, limit)
        if isinstance(result, Refusal):
            if result.counted and (capped := _count_failure(store.ctx)) is not None:
                return _answer(capped)
        elif grant is not None and (changed := approval.verify(grant, result)):
            return _answer(changed)
        if drift_guard:
            result = guard(path, raw, before, result, limit)
        if isinstance(result, Refusal):
            return _answer(result)
        fields = dict(result.fields)
        if result.write:
            ctx.check_profile()
            store_file.save(path, result.entries)
    store.ctx.state.extra.pop(_FAILURES_KEY, None)  # progress: the cap counts consecutive failures
    return _answer({
        "success": True, "done": True, "target": store.target, "usage": _percent(result.entries, limit),
        "entry_count": len(result.entries), "message": result.message, **fields,
        # No entries echoed: they invite the model to find more to fix and repeat the call.
        "note": "Write saved. This update is complete — do not repeat it."})


def _percent(entries: list[str], limit: int) -> str:
    current = edits.size(entries)
    pct = min(100, int((current / limit) * 100)) if limit > 0 else 0
    return f"{pct}% — {current:,}/{limit:,} chars"


def _count_failure(ctx: ToolContext) -> dict[str, object] | None:
    """Count a failed consolidation; past the cap, the terminal answer. The count starts over each
    turn."""
    turn, count = ctx.state.extra.get(_FAILURES_KEY) or (None, 0)
    count = count + 1 if turn == ctx.turn else 1
    ctx.state.extra[_FAILURES_KEY] = (ctx.turn, count)
    if count <= _MAX_FAILURES_PER_TURN:
        return None
    return {"success": False, "done": True, "error": (
        f"Memory consolidation failed {count} times this turn. Stop retrying memory calls — leave memory unchanged "
        "for now and continue with your reply to the user. The fact can be saved in a later turn.")}


def guard(path: Path, raw: str, before: list[str], result: Change | Refusal, limit: int) -> Change | Refusal:
    """*result* checked against drift in *raw*, the file as read under the lock: an entry longer than
    the whole store's limit (free text appended without `§`, or an entry from before the limit was
    lowered) blocks any write that adds or rewrites text, since saving the parsed view could lose what
    that text meant. A delete may still drop it, after a snapshot."""
    if max(map(len, store_file.parse(raw)), default=0) <= limit:
        return result
    if isinstance(result, Refusal):
        return _drift(path, raw) if result.over_budget else result
    if not result.write:
        return result
    if not set(result.entries) <= set(before):
        return _drift(path, raw)
    if any(len(e) > limit for e in before if e not in result.entries):
        snapshot = store_file.backup(path, raw)
        if snapshot.endswith(store_file.BACKUP_FAILED):  # no copy, so no delete of possibly glued text
            return _drift(path, raw, snapshot)
        return replace(result, fields={**result.fields, "drift_backup": snapshot})
    return result


def _drift(path: Path, raw: str, snapshot: str | None = None) -> Refusal:
    snapshot = snapshot or store_file.backup(path, raw)
    target = "user" if path.name == _FILES["user"] else "memory"
    return Refusal(
        f"Refusing to write {path.name}: it holds an entry larger than the whole store's char limit, i.e. free-form "
        "text written without § delimiters (the patch tool, a shell append, a manual edit). Rewriting it would lose "
        f"that text. A snapshot was saved to {snapshot}. Resolve the drift first — either rewrite the file as a clean "
        "§-delimited list of entries, or move the extra content out — then retry. This guard exists to prevent "
        "silent data loss (issue #26045).",
        {"drift_backup": snapshot, "remediation": (
            "Open the .bak file, integrate the missing entries into the memory tool with one add op per entry via "
            f"memory(target='{target}', operations=[{{action: 'add', content: ...}}]), then remove or rewrite the "
            "original file to a clean state.")})
