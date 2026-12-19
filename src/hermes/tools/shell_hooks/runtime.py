"""Resolve first-use consent at session open and recheck it before each configured command."""

import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.core.config.views import ConfigRoot
from hermes.core.environ import as_flag
from hermes.tools.shell_hooks.config import Script, configured
from hermes.tools.shell_hooks.consent import Consent
from hermes.tools.shell_hooks.run import Block, Directive, Escalate, Modify, Runner

if TYPE_CHECKING:
    from hermes.core.config.store import Config
    from hermes.core.home import Home
    from hermes.model import Cancel
    from hermes.tools.registry.types import ToolContext

_log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Live:
    runner: Runner
    commands: dict[str, tuple[Script, ...]]

    def fire(self, event: str, fields: Mapping[str, object], cancel: Cancel) -> list[Directive]:
        matching = self.commands.get(event)
        if not matching:
            return []
        answers = []
        consent = Consent(self.runner.home)
        tool = str(fields.get("tool_name") or "")
        for script in matching:
            if not script.matches(tool) or script.key not in consent.entries():
                continue
            result = self.runner.run(script, fields, stop=lambda: cancel.is_set)
            if result.status == "cancelled" or cancel.is_set:
                return [Block("Hook interrupted.")]
            if result.status != "exited" or result.code:
                status = result.status if result.code is None else f"exit {result.code}"
                _log.warning("Shell hook %s: %s", event, status)
            if answer := result.decision(script):
                answers.append(answer)
        return answers

    def before(self, ctx: ToolContext, name: str, call: str, args: dict[str, object]) -> Block | None:
        """Shallow merge every modification. A veto always wins over a request for review."""
        responses = self.fire("pre_tool_call", tool_fields(ctx, name, call, args), ctx.cancel)
        first: Escalate | None = None
        for response in responses:
            if isinstance(response, Block):
                return response
            if isinstance(response, Modify):
                args.update(response.args)
            if isinstance(response, Escalate) and first is None:
                first = response
        if first:
            from hermes.tools.approval.gate import hook_approval

            if refused := hook_approval(name, first.message, first.rule or name, ctx):
                return Block(refused.message, by=refused.by)
        return None


def tool_fields(ctx: ToolContext, name: str, call: str, args: Mapping[str, object]) -> dict[str, object]:
    return {"tool_name": name, "args": args, "session_id": ctx.session_id or "",
            "task_id": ctx.session_id or "", "tool_call_id": call}


def activate(home: Home, config: Config, env: Mapping[str, str], cwd: Path, *, accept: bool,
             confirm: Callable[[Script], bool] | None = None, delegated: bool = False) -> Live | None:
    """Only explicit opt-in or a local consent prompt grants new (event, command) pairs."""
    if not config.data.get("hooks") or as_flag(env.get("HERMES_SAFE_MODE", "")):
        return None
    root = config.view(ConfigRoot)
    scripts = configured(root.hooks)
    if not scripts:
        return None
    consent = Consent(home)
    automatic = accept or as_flag(env.get("HERMES_ACCEPT_HOOKS", "")) or root.hooks_auto_accept
    if automatic or confirm:
        pending = {}
        known = consent.entries()
        for script in scripts:
            if script.key not in known:
                pending.setdefault(script.key, script)
        consent.grant([s for s in pending.values() if automatic or (confirm and confirm(s))], cwd)
    commands: dict[str, list[Script]] = {}
    seen = set()
    for script in scripts:
        identity = (*script.key, script.matcher)
        if identity not in seen:
            commands.setdefault(script.event, []).append(script)
            seen.add(identity)
    owned = not delegated and not env.get("HERMES_CRON_SESSION") and not env.get("HERMES_DELEGATED_CHILD_CONTEXT")
    task = env.get("HERMES_KANBAN_TASK", "").strip() if owned else ""
    return Live(Runner(home, cwd, env, task), {name: tuple(items) for name, items in commands.items()})


def notify_session_delete(home: Home, config: Config, env: Mapping[str, str], cwd: Path,
                          session_ids: Sequence[str], *, reason: str = "delete", primary: str | None = None) -> None:
    """`on_session_delete` once for conversations a committed delete removed (`main`'s
    session_retention.emit_session_deleted: `session_id` the one asked for, `deleted_ids` when more went, `reason`,
    `profile`). Only commands already granted run (no consent is asked here); a failing hook never undoes the delete."""
    from hermes.model import Cancel

    ids = sorted({sid for sid in session_ids if sid})
    if not ids:
        return
    live = activate(home, config, env, cwd, accept=False)
    if live is None:
        return
    fields: dict[str, object] = {"session_id": primary if primary in ids else ids[0], "reason": reason,
                                 "profile": str(home.profile)}
    if len(ids) > 1:
        fields["deleted_ids"] = ids
    try:
        live.fire("on_session_delete", fields, Cancel())
    except OSError:
        _log.warning("on_session_delete hook failed", exc_info=True)
