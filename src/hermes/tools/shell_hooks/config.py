"""A script is configured per event. Its consent is independent of its tool filter."""

import os
import re
import shlex
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from hermes.core.json import as_array, as_object, as_str
from hermes.core.scalars import parse_int

_TOOL = {"pre_tool_call", "on_tool_start", "post_tool_call"}
EVENTS = frozenset({
    *_TOOL, "transform_terminal_output", "transform_tool_result", "transform_llm_output",
    "pre_llm_call", "post_llm_call", "on_stream_start", "on_stream_delta", "on_stream_end", "on_interim_message",
    "pre_verify", "pre_api_request", "post_api_request", "api_request_error", "pre_auxiliary_call",
    "post_auxiliary_call", "transform_api_error_classification", "on_session_start", "on_session_end",
    "on_session_finalize", "on_session_reset", "on_session_delete", "on_session_open", "on_skill_lifecycle",
    "subagent_start", "subagent_stop", "pre_gateway_dispatch", "post_gateway_admission", "agent_loop_stopped",
    "pre_approval_request", "post_approval_response", "on_human_input_request", "on_human_input_resolved",
    "on_session_prompt", "on_session_prompt_settled", "on_room_member_activity", "pre_transcription",
    "kanban_task_claimed", "kanban_task_completed", "kanban_task_blocked", "on_kanban_worker_spawned",
    "on_kanban_worker_exited", "on_kanban_worker_stale_claim", "on_kanban_task_updated", "on_kanban_dispatch_tick",
    "gateway_platform_event", "pre_command", "post_compaction", "post_curator_run",
})
_SCRIPTS = {".sh", ".bash", ".zsh", ".fish", ".py", ".pyw", ".rb", ".pl", ".lua", ".js", ".mjs", ".cjs", ".ts"}


@dataclass(frozen=True, slots=True)
class Script:
    event: str
    command: str
    matcher: str = ""
    timeout: int = 60
    fail_closed: bool = False

    @property
    def key(self) -> tuple[str, str]:
        return self.event, self.command

    def matches(self, tool: str | None) -> bool:
        if not self.matcher:
            return True
        if not tool:
            return False
        try:
            return re.fullmatch(self.matcher, tool) is not None
        except re.error:
            return self.matcher == tool

    def argv(self) -> list[str]:
        args = shlex.split(os.path.expanduser(self.command), posix=os.name != "nt")
        if os.name == "nt":
            args = [value[1:-1] if len(value) >= 2 and value[0] in ("'", '"') and value[0] == value[-1]
                    else value for value in args]
            if args and (prefix := {".sh": "bash", ".bash": "bash", ".py": "python"}.get(Path(args[0]).suffix)):
                args.insert(0, prefix)
        return args

    def script(self, cwd: Path) -> Path:
        args = self.argv()
        candidate = next((item for item in args if Path(item).suffix.lower() in _SCRIPTS), None)
        if candidate is None:
            candidate = next((item for item in args if "/" in item or item.startswith("~")), args[0])
        return cwd / Path(candidate).expanduser()

    def executable(self, cwd: Path) -> bool:
        try:
            script = self.script(cwd)
            direct = script == cwd / self.argv()[0]
            return script.is_file() and os.access(script, os.X_OK if direct else os.R_OK)
        except (ValueError, OSError, RuntimeError):
            return False

    def mtime(self, cwd: Path) -> str | None:
        try:
            stamp = self.script(cwd).stat().st_mtime
            return datetime.fromtimestamp(stamp, UTC).isoformat().replace("+00:00", "Z")
        except (ValueError, OSError, RuntimeError, OverflowError):
            return None


def configured(hooks: object) -> tuple[Script, ...]:
    scripts = []
    for event, items in (as_object(hooks) or {}).items():
        if event not in EVENTS or event == "transform_api_error_classification":
            continue
        for row in as_array(items) or ():
            fields = as_object(row) or {}
            command = (as_str(fields.get("command")) or "").strip()
            if not command:
                continue
            matcher = (as_str(fields.get("matcher")) or "").strip() if event in _TOOL else ""
            limit = parse_int(fields.get("timeout"), 60)
            closed = fields.get("fail_closed", fields.get("failClosed")) is True and event == "pre_tool_call"
            scripts.append(Script(event, command, matcher, min(limit, 300) if limit > 0 else 60, closed))
    return tuple(scripts)


@dataclass(frozen=True, slots=True)
class Target:
    label: str
    url: str
    events: tuple[str, ...]
    matcher: str
    timeout: int
    signed: bool


def outbound(hooks: object, env: Mapping[str, str]) -> list[Target]:
    targets = []
    for item in as_array((as_object(hooks) or {}).get("outbound")) or ():
        entry = as_object(item) or {}
        url = (as_str(entry.get("url")) or "").strip()
        events = tuple(name for name in as_array(entry.get("events")) or () if isinstance(name, str) and name in EVENTS)
        if not events or not url.lower().startswith(("http://", "https://")):
            continue
        label = (as_str(entry.get("name")) or "").strip() or url
        matcher = (as_str(entry.get("matcher")) or "").strip() if _TOOL.intersection(events) else ""
        limit = min(60, max(1, parse_int(entry.get("timeout"), 10)))
        key = (as_str(entry.get("secret_env")) or "").strip()
        targets.append(Target(label, url, events, matcher, limit, bool(env.get(key) if key else entry.get("secret"))))
    return targets
