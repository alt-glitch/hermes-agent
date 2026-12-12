"""Operator review of proposed profile changes, shared by terminal, Desktop and chat."""

import json
from typing import Protocol

from hermes.core.config.store import ConfigStore, Unreadable
from hermes.core.profiles.ownership import ProfileOwner
from hermes.core.text import sanitize_display_text
from hermes.slash.registry import Surface
from hermes.slash.reply import Call, Host, Reply
from hermes.tools.knowledge import pending
from hermes.tools.knowledge.memory import approval, handler
from hermes.tools.knowledge.skills import manage
from hermes.tools.registry.types import ConversationState, ToolContext

_CHANGES = {"patch": "Patched entry (as it was before the edit)",
            "remove": "Removed entry (re-add anything you still need)",
            "replace": "Overwrote entire entry (re-add anything you still need)"}

_ON = frozenset({"on", "true", "yes", "1", "enable", "enabled"})
_OFF = frozenset({"off", "false", "no", "0", "disable", "disabled"})


class ReviewHost(Host, Protocol):
    @property
    def profile_owner(self) -> ProfileOwner | None: ...


def _mode(owner: ProfileOwner, subsystem: pending.Subsystem, args: list[str], state: str) -> str:
    if not args:
        return f"{state}\nSet with: /{subsystem} approval <on|off>"
    value = args[0].lower()
    if len(args) != 1 or value not in _ON | _OFF:
        return f"Invalid value '{value}'. Use: on or off."
    owner.check()
    ConfigStore(owner.path).set((subsystem, "write_approval"), value in _ON)
    owner.check()
    return f"{subsystem}.write_approval set to '{'on' if value in _ON else 'off'}'."


def _list(subsystem: pending.Subsystem, proposals: list[pending.Proposal]) -> str:
    if not proposals:
        return f"No pending {subsystem} writes."
    lines = [f"Pending {subsystem} writes ({len(proposals)}):"]
    for row in proposals:
        tag = " [auto]" if row.background else ""
        lines.append(f"  {row.key}{tag}  {' '.join(row.summary.splitlines())}")
        if subsystem == "memory":
            lines.extend(f"      {line}" for line in approval.details(row.payload).splitlines())
    lines.extend(["", f"Apply: /{subsystem} approve <id>   Reject: /{subsystem} reject <id>"])
    if subsystem == "skills":
        lines.append("Review full diff: /skills diff <id>")
    return "\n".join(lines)


def _approve_one(owner: ProfileOwner, ctx: ToolContext, subsystem: pending.Subsystem, row: pending.Proposal,
                 changes: list[str]) -> str:
    problem = ""

    def apply() -> bool:
        nonlocal problem
        if subsystem == "skills" and row.background and "_reviewed" not in row.payload:
            problem = "No reviewed revision is available. Reject and recreate this proposal."
            return False
        replay = manage.replay if subsystem == "skills" else handler.replay
        result = json.loads(replay(row.payload, ctx))
        if not result.get("success"):
            problem = str(result.get("error") or "Could not apply the proposal.")
            return False
        if subsystem == "memory":
            for op in approval.operations(row.payload):
                if entry := op.get("matched_entry"):
                    label = _CHANGES.get(str(op.get("action")))
                    if label:
                        changes.append(f"{label}:\n  {row.key}: {entry}")
        return True

    pending.decide(owner, subsystem, row, apply)
    return problem


def _review(call: Call[ReviewHost], owner: ProfileOwner, subsystem: pending.Subsystem) -> str:
    host = call.host
    args = call.args.split()
    command = args.pop(0).lower() if args else ""
    config = ConfigStore(owner.path).load(lookup=host.environ.get)
    enabled = pending.enabled(config, subsystem)
    state = f"{subsystem}.write_approval = {'on' if enabled else 'off'}"
    if command in ("mode", "approval"):
        return _mode(owner, subsystem, args, state)
    proposals = pending.proposals(owner, subsystem)
    if command == "" or command == "pending":
        listing = _list(subsystem, proposals)
        if interrupted := pending.interrupted(owner, subsystem):
            listing += (f"\nInterrupted reviews in pending/{subsystem}/: {', '.join(interrupted)}. "
                        "Check the current data first. Rename a proposal from .applying to .json only "
                        "if it did not take effect and should be reviewed again.")
        return listing if command else f"{state}\n\n{listing}"

    platform = "gateway" if host.surface is Surface.GATEWAY else "cli"
    ctx = ToolContext(host.home, host.cwd, host.environ, config, host.session_id or "", platform,
                      ConversationState(profile_owner=owner))
    if command == "diff" and subsystem == "skills":
        if len(args) != 1:
            return "Usage: /skills diff <id>"
        row = next((item for item in proposals if item.key == args[0]), None)
        if row is None:
            return f"No pending skill write with id '{args[0]}'."
        diff = f"# Pending skill write {row.key}: {row.summary}\n\n{manage.preview(row.payload, ctx)}"
        if host.surface is Surface.GATEWAY and len(diff) > 3000:
            return diff[:3000] + f"\n… Full proposal in pending/skills/{row.key}.json"
        return diff
    approve = command in ("approve", "apply")
    reject = command in ("reject", "deny", "drop")
    if not approve and not reject:
        return f"Unknown /{subsystem} subcommand. Use pending, approve <id>, reject <id> or approval <on|off>."
    if len(args) != 1:
        return f"Usage: /{subsystem} approve|reject <id>  (or 'all')"
    target = args[0]
    all_rows = target.lower() == "all"
    if not proposals and approve:
        return f"No pending {subsystem} writes."
    rows = proposals if all_rows else [row for row in proposals if row.key == target]
    if not rows and not all_rows:
        return f"No pending {subsystem} write with id '{target}'."
    if reject:
        for row in rows:
            pending.decide(owner, subsystem, row, lambda: True)
        if all_rows:
            return f"Rejected {len(rows)} pending {subsystem} write(s)."
        return f"Rejected pending {subsystem} write '{target}'."
    failures: list[str] = []
    changes: list[str] = []
    for row in rows:
        if problem := _approve_one(owner, ctx, subsystem, row, changes):
            failures.append(f"  {row.key}: {problem}")
    result = f"Approved {len(rows) - len(failures)} {subsystem} write(s)."
    if failures:
        changes.extend(["Failed:", *failures])
    return "\n".join([result, *changes])


def review(call: Call[ReviewHost]) -> Reply:
    owner = call.host.profile_owner
    if owner is None or owner.path != call.host.home.path:
        return Reply.say("Reopen the original profile to review pending changes.")
    try:
        owner.check()
        answer = _review(call, owner, "skills" if call.command.name == "skills" else "memory")
        owner.check()
    except (OSError, ValueError, Unreadable, RecursionError):
        return Reply.say("Unable to finish the review. Check the profile and pending folder before retrying.")
    return Reply.say(*sanitize_display_text(answer).split("\n"))
