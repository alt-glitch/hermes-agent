"""The skill_manage handler: the advertised `operations` array (applied atomically) and the flat
single-op shape old transcripts and staged writes replay.

Per op, in order: the user's lock, the `skills.write_approval` gate (stage instead of write), the
argument shape, the name, then the edit under the skill's lock, then what it leaves for others (usage
record, audit ledger). `replay` applies a staged write once the user approved it."""

import json
import os
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

from hermes.core.home import Home
from hermes.core.profiles.ownership import ProfileOwner
from hermes.core.scalars import parse_bool
from hermes.tools.knowledge import pending
from hermes.tools.knowledge.skills import batch as batch
from hermes.tools.knowledge.skills import curator_jobs, review, usage
from hermes.tools.knowledge.skills import edits as edit
from hermes.tools.knowledge.skills import records as records
from hermes.tools.knowledge.skills.catalog import SkillEntry
from hermes.tools.knowledge.skills.settings import SkillSettings
from hermes.tools.knowledge.skills.writes import document as document
from hermes.tools.knowledge.skills.writes import locked as _locked
from hermes.tools.registry.types import ToolContext
from hermes.tools.scheduling import jobs

ACTIONS = ("create", "edit", "patch", "delete", "write_file", "remove_file")
_FLAT = ("content", "category", "file_path", "file_content", "old_string", "new_string", "replace_all",
         "absorbed_into")


def _error(message: str) -> str:
    from hermes.tools.registry.dispatch import tool_error

    return tool_error(message, success=False)


def _dumps(result: Mapping[str, Any]) -> str:
    return json.dumps(result, ensure_ascii=False)


def _skills(ctx: ToolContext) -> edit.Skills:
    settings = SkillSettings.parse(ctx.home, ctx.config, ctx.environ, cwd=ctx.cwd)
    section = ctx.config.get("skills")
    scan = parse_bool(section.get("guard_agent_created"), False) if isinstance(section, dict) else False
    return edit.Skills(settings, Path(os.fspath(ctx.home.root)), ctx.home.profile.name, scan,
                       autonomous=ctx.state.reviewed_skills is not None, owner=ctx.state.profile_owner)


# --- locks ---------------------------------------------------------------------------------------


class Changed(Exception):
    """The skill no longer resolves to the file the user reviewed."""


def edit_document(home: Home, settings: SkillSettings, entry: SkillEntry, revision: str, content: str) -> None:
    """A user edit shares the agent's locks and validation. Only agent edits obey the user lock."""
    skills = edit.Skills(settings, home.root, home.profile.name, scan=False)
    name = entry.load_name or entry.name
    with _locked(skills, [name]):
        if skills.find(name) != entry.skill_dir or document(entry.path)[1] != revision:
            raise Changed
        result = edit.rewrite(skills, name, content)
        if not result["success"]:
            raise ValueError(result["error"])


def activity(settings: SkillSettings) -> dict[str, tuple[int, bool]] | None:
    """One sidecar read per inventory. A read failure is distinct from an unused skill."""
    try:
        data = records._read_usage(settings.local)
    except (OSError, ValueError):
        return None
    values: dict[str, tuple[int, bool]] = {}
    for name, row in data.items():
        if isinstance(row, dict):
            count = sum(usage._count(row.get(k)) for k in ("use_count", "view_count", "patch_count"))
            values[name] = count, bool(row.get("locked"))
    return values


def is_locked(settings: SkillSettings, directory: str) -> bool:
    return records.flag(settings.local, directory, "locked")


def set_locked(settings: SkillSettings, directory: str, locked: bool) -> None:
    """Lock records use directory names, which may differ from declared load names."""
    def change(data: dict[str, Any]) -> None:
        if directory not in data:
            data[directory] = usage._empty_record()
        record = data[directory]
        if not isinstance(record, dict):
            raise ValueError("invalid skill record")
        record["locked"] = locked

    usage._update(settings.local, change)


def _lock_refusal(skills: edit.Skills, name: str, action: str) -> dict[str, Any] | None:
    """A skill the user locked refuses every change but a create. An unreadable lock record lets a
    foreground write through: one damaged file must not freeze every skill edit."""
    if action == "create" or not name:
        return None
    candidates = {name, Path(name).name}
    if (found := skills.find(name)) is not None:
        candidates.add(found.name)
    try:
        locked = next((c for c in sorted(candidates) if records.flag(skills.local, c, "locked")), None)
    except (OSError, ValueError):
        return None
    if locked is None:
        return None
    return edit.refuse(f"Refusing {action}: Skill '{locked}' is locked by the user, so the agent cannot change it: "
                       "skill_manage, write_file, patch and terminal all refuse. Don't retry or work around it (no "
                       "copying it under another name); tell the user what you would change. They can unlock it with "
                       f"`hermes curator unlock {locked}` or the lock switch in Desktop.", _locked=True)


# --- one op --------------------------------------------------------------------------------------


def _act(skills: edit.Skills, action: str, name: str, a: Mapping[str, Any]) -> dict[str, Any] | str:
    if action == "create":
        return edit.create(skills, name, a["content"], a["category"])
    if action == "edit":
        return edit.rewrite(skills, name, a["content"])
    if action == "patch":
        if a["content"]:
            return edit.rewrite(skills, name, a["content"])
        return edit.patch(skills, name, a["old_string"], a["new_string"], a["file_path"], bool(a["replace_all"]))
    if action == "delete":
        return edit.delete(skills, name, a["absorbed_into"])
    if action == "write_file":
        return edit.write_file(skills, name, a["file_path"], a["file_content"])
    if action == "remove_file":
        return edit.remove_file(skills, name, a["file_path"])
    return edit.refuse(f"Unknown action '{action}'. Use: create, edit, patch, delete, write_file, remove_file")


def _staged(ctx: ToolContext, payload: Mapping[str, Any], gist: str) -> str:
    ctx.check_profile()
    if ctx.state.reviewed_skills is not None:
        payload = {**payload, "_reviewed": sorted(ctx.state.reviewed_skills)}
        if ctx.state.curator == "live":
            owner = ctx.state.profile_owner or ProfileOwner.bind(ctx.home.path)
            owner.check()
            payload["_curator"] = True
            payload["_profile"] = list(owner.identity or ())
    try:
        pending_id = pending.stage(ctx, "skills", payload, gist)
    except (OSError, ValueError, TypeError, RecursionError):
        return _error("Could not stage the skill write. Nothing was saved. Check the pending folder.")
    return _dumps({"success": True, "staged": True, "pending_id": pending_id, "gist": gist,
                   "message": pending.staged_message(ctx, "skills")})


def _single(ctx: ToolContext, skills: edit.Skills, action: str, name: str, a: Mapping[str, Any], gate: bool,
            in_batch: bool = False) -> str:
    if (refusal := _lock_refusal(skills, name, action)) is not None:
        return _dumps(refusal)
    viewed = ctx.state.reviewed_skills
    if (refusal := review.check(skills, action, name, a, viewed, curator=bool(ctx.state.curator))) is not None:
        return _dumps(refusal)
    if gate and action in ACTIONS and pending.requires_review(ctx, "skills"):
        payload = {"action": action, "name": name, **{k: a[k] for k in _FLAT if a[k] is not None}}
        gist = records.gist(action, name, a)
        if ctx.state.curator == "live" and action == "delete":
            umbrella = str(a["absorbed_into"]).strip()
            try:
                revisions = curator_jobs.proposal(ctx, skills, name, umbrella)
            except (OSError, ValueError, jobs.StoreError):
                return _error("Could not verify the scheduled jobs. Nothing was staged.")
            payload["_jobs"] = revisions
            gist = f"Archive '{name}' into '{umbrella}'"
            if revisions:
                gist += f" and update {len(revisions)} scheduled job{'s' if len(revisions) != 1 else ''}"
        return _staged(ctx, payload, gist)
    if (err := batch.shape_error(action, a)) is not None:
        return _error(err)
    if (err := edit.name_error(name if action == "create" or not name else Path(name).name)) is not None:
        return _dumps(edit.refuse(err))
    home = Path(os.fspath(ctx.home))
    archive = viewed is not None and action == "delete"
    names = [name, str(a["absorbed_into"]).strip()] if archive else [name]
    with _locked(skills, names, targets_too=not in_batch):
        ctx.check_profile()
        if (refusal := _lock_refusal(skills, name, action)) is not None:
            return _dumps(refusal)
        if (refusal := review.check(skills, action, name, a, viewed, curator=bool(ctx.state.curator))) is not None:
            return _dumps(refusal)
        ledger = records.ledger_on(ctx.config)
        before = records.snapshot(home, skills.find(name)) if ledger else []
        result = review.archive(ctx, skills, name, names[1]) if archive else _act(skills, action, name, a)
        if isinstance(result, dict) and result.get("success"):
            _record(ctx, skills, action, name, a, before if ledger else None)
    return result if isinstance(result, str) else _dumps(result)


def _record(ctx: ToolContext, skills: edit.Skills, action: str, name: str, a: Mapping[str, Any],
            before: list[dict[str, str]] | None) -> None:
    """The audit row and the usage record of a change that landed (telemetry: never fails the call)."""
    home = Path(os.fspath(ctx.home))
    autonomous = ctx.state.reviewed_skills is not None
    if before is not None:
        evidence: dict[str, Any] = (
            {"absorbed_into": a["absorbed_into"], "archived": autonomous} if action == "delete" else {})
        evidence.update({k: v for k, v in (("session_id", ctx.session_id), ("file_path", a["file_path"])) if v})
        try:
            after = records.snapshot(home, skills.find(name))
        except OSError:
            after = []
        records.append_ledger(home, action, name, before, after, evidence, actor="curator" if autonomous else "agent")
    if action == "create":
        records.record_created(skills.local, name, agent_created=autonomous)
    elif action == "delete":
        if not autonomous:
            records.forget(skills.local, name)
    elif action in ACTIONS:
        records.record_patch(skills.local, name)


# --- the handler ---------------------------------------------------------------------------------


def _flat(args: Mapping[str, Any]) -> dict[str, Any]:
    return {**{k: args.get(k) for k in _FLAT}, "replace_all": args.get("replace_all", False)}


def _batch(ctx: ToolContext, skills: edit.Skills, ops: Any, default_name: str | None, gate: bool) -> str:
    if not isinstance(ops, list) or not ops:
        return _error("operations must be a non-empty array.")
    if len(ops) > batch.MAX_OPS:
        return _error(f"operations is capped at {batch.MAX_OPS} ops per call.")
    if any(isinstance(op, dict) and op.get("action") == "delete" for op in ops):
        if len(ops) != 1:
            return _error("delete must be the SOLE op in its call — it doesn't compose with other ops' rollback.")
        name = ops[0].get("name") or default_name
        if not name:
            return _error("operations[0] (delete) needs a 'name'.")
        return _single(ctx, skills, "delete", name, {**_flat({}), "absorbed_into": ops[0].get("absorbed_into")}, gate)
    names = batch.validate(ops, default_name, lambda n, act: (
        None if (r := _lock_refusal(skills, n, act)) is None else _dumps(r)))
    if isinstance(names, str):
        return names if names.startswith("{") else _error(names)
    if ctx.state.reviewed_skills is not None:
        for op, name in zip(ops, names, strict=True):
            if (refusal := review.check(skills, op["action"], name, op, ctx.state.reviewed_skills,
                                        curator=bool(ctx.state.curator))) is not None:
                return _dumps(refusal)
    if gate and pending.requires_review(ctx, "skills"):
        acts = ", ".join(op["action"] for op in ops)
        staged = [{**op, "name": name} for op, name in zip(ops, names, strict=True)]
        return _staged(ctx, {"action": "batch", "operations": staged},
                       f"batch({len(ops)} ops: {acts}) on {', '.join(sorted(set(names)))}")
    if (viewed := ctx.state.reviewed_skills) is not None:
        skills = replace(skills, batch_revisions=set(viewed))
        ctx = replace(ctx, state=replace(ctx.state, reviewed_skills=skills.batch_revisions))
    with _locked(skills, names):
        ctx.check_profile()
        return batch.run(ops, names, skills, ctx.environ.get("TMPDIR") or None,
                         lambda op: _single(ctx, skills, str(op.get("action", "")), op["name"], _flat(op), False, True))


def _apply(args: Mapping[str, Any], ctx: ToolContext, gate: bool) -> str:
    ctx.check_profile()
    if ctx.state.curator == "preview":
        return _error("The curator preview is read-only.")
    skills = _skills(ctx)
    if args.get("operations") is not None:
        return _batch(ctx, skills, args["operations"], args.get("name") or None, gate)
    return _single(ctx, skills, str(args.get("action") or ""), str(args.get("name") or ""), _flat(args), gate)


def skill_manage(args: Mapping[str, Any], ctx: ToolContext) -> str:
    return _apply(args, ctx, gate=True)


def preview(payload: Mapping[str, Any], ctx: ToolContext) -> str:
    """A batch is reviewed in execution order and never written during preview."""
    skills = _skills(ctx)
    multiple = payload.get("action") == "batch"
    ops = payload.get("operations") if multiple else [payload]
    if not isinstance(ops, list) or not ops or len(ops) > batch.MAX_OPS:
        return "(invalid batch)"
    staged: dict[tuple[str, str], str] = {}
    parts: list[str] = []
    for index, op in enumerate(ops, 1):
        if not isinstance(op, dict) or op.get("action") not in ACTIONS or not isinstance(op.get("name"), str):
            return "(invalid skill operation)"
        action, name = op["action"], op["name"]
        if multiple:
            parts.append(f"## op {index}/{len(ops)}: {records.gist(action, name, op)}")
        if error := batch.shape_error(action, op):
            return f"(operation would fail: {error})"
        ctx.check_profile()
        parts.append(edit.preview(skills, action, name, op, staged))
    return "\n\n".join(parts)


def replay(payload: Mapping[str, Any], ctx: ToolContext) -> str:
    """Apply a write staged under `pending/skills/` that the user approved: the same path, minus the gate."""
    if "_reviewed" in payload:
        revisions = payload["_reviewed"]
        if not isinstance(revisions, list) or any(not isinstance(v, str) for v in revisions):
            return _error("Invalid skill review revisions.")
        if payload.get("_curator") is True:
            owner = ProfileOwner.bind(ctx.home.path)
            if owner.problem() or payload.get("_profile") != list(owner.identity or ()):
                return _error("The profile owning this proposal changed. Review the merge again.")
        expected = payload.get("_jobs", [])
        if not isinstance(expected, list) or not all(isinstance(v, str) for v in expected):
            return _error("Invalid scheduled job revisions.")
        ctx = replace(ctx, state=replace(ctx.state, reviewed_skills=set(revisions),
                                         approved_job_revisions=tuple(expected), curator_merges=[],
                                         curator="live" if payload.get("_curator") is True else None))
    if payload.get("action") == "batch":
        return _apply({"operations": payload.get("operations")}, ctx, gate=False)
    return _apply(payload, ctx, gate=False)
