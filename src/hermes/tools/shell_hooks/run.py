"""The same subprocess and response semantics for live turns and synthetic hook checks."""

import json
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from hermes.core.home import Home
from hermes.core.json import JsonObject, NotJson, as_object, as_str, parse_object
from hermes.core.profiles import ownership
from hermes.tools.exec import spawn
from hermes.tools.exec.child_env import child_environ
from hermes.tools.registry.types import DeniedBy
from hermes.tools.shell_hooks.config import Script

_DEFAULT_BLOCK = "Blocked by shell hook."


@dataclass(frozen=True, slots=True)
class Block:
    message: str
    by: DeniedBy = "hook"              # a person, when the hook escalated and they refused


@dataclass(frozen=True, slots=True)
class Modify:
    args: JsonObject


@dataclass(frozen=True, slots=True)
class Escalate:
    message: str
    rule: str


@dataclass(frozen=True, slots=True)
class Continue:
    message: str


@dataclass(frozen=True, slots=True)
class Context:
    text: str


type Directive = Block | Modify | Escalate | Continue | Context


def wire(answer: Directive) -> JsonObject:
    match answer:
        case Block(message):
            return {"action": "block", "message": message}
        case Modify(args):
            return {"action": "modify", "args": args}
        case Escalate(message, rule):
            result: JsonObject = {"action": "approve"}
            if message:
                result["message"] = message
            if rule:
                result["rule_key"] = rule
            return result
        case Continue(message):
            return {"action": "continue", "message": message}
        case Context(text):
            return {"context": text}


def _response(event: str, data: JsonObject) -> Directive | None:
    if event in ("pre_tool_call", "pre_llm_call"):
        if data.get("action") == "block":
            return Block(as_str(data.get("message") or data.get("reason")) or _DEFAULT_BLOCK)
        if data.get("decision") == "block":
            return Block(as_str(data.get("reason") or data.get("message")) or _DEFAULT_BLOCK)
    if event == "pre_tool_call":
        for verb, key in (("action", "args"), ("decision", "tool_input")):
            if data.get(verb) == "modify" and (args := as_object(data.get(key))) is not None:
                return Modify(args)
        if data.get("action") == "approve":
            return Escalate((as_str(data.get("message")) or "").strip(), (as_str(data.get("rule_key")) or "").strip())
        return None
    if event == "pre_verify":
        action = str(data.get("action") or data.get("decision") or "").strip().lower()
        text = (as_str(data.get("message") or data.get("reason")) or "").strip()
        return Continue(text) if text and action in ("continue", "block") else None
    context = as_str(data.get("context")) or ""
    return Context(context) if context.strip() else None


@dataclass(frozen=True, slots=True)
class Result:
    status: Literal["exited", "timeout", "error", "cancelled"]
    elapsed: float = 0
    code: int | None = None
    out: str = ""
    err: str = ""

    def decision(self, script: Script) -> Directive | None:
        if self.status == "cancelled":
            return Block("Hook interrupted.")
        reason = ""
        answer = None
        if self.status != "exited":
            reason = self.err if self.status == "error" else f"timed out after {script.timeout}s"
        else:
            if self.out.strip():
                try:
                    answer = _response(script.event, parse_object(self.out.strip()))
                except NotJson:
                    reason = "unparseable stdout (expected a JSON object)"
            if self.code == 2 and script.event == "pre_tool_call" and not isinstance(answer, Block):
                return Block(self.err.strip()[:400] or _DEFAULT_BLOCK)
            if self.code and answer is None:
                reason = f"hook exited {self.code} with no directive"
        if script.fail_closed and reason:
            return Block(f"hook {script.command} failed closed: {reason}")
        return answer


@dataclass(frozen=True, slots=True)
class Runner:
    home: Home
    cwd: Path
    env: Mapping[str, str]
    kanban_task: str = ""

    def _payload(self, event: str, fields: Mapping[str, object]) -> bytes:
        extra = {key: value for key, value in fields.items()
                 if key not in ("tool_name", "args", "session_id", "parent_session_id")}
        extra["kanban_task_id"] = self.kanban_task
        document = dict(hook_event_name=event, tool_name=fields.get("tool_name"),
                        tool_input=as_object(fields.get("args")),
                        session_id=fields.get("session_id") or fields.get("parent_session_id") or "",
                        cwd=str(self.cwd), profile=self.home.profile.name, extra=extra)
        return json.dumps(document, ensure_ascii=False, default=str).encode("utf-8", "replace")

    def run(self, script: Script, fields: Mapping[str, object], *, stop: Callable[[], bool] = lambda: False) -> Result:
        if stop():
            return Result("cancelled")
        try:
            argv = script.argv()
        except ValueError as error:
            return Result("error", err=f"command {script.command!r} cannot be parsed: {error}")
        if not argv:
            return Result("error", err="empty command")
        if ownership.marker(self.home):
            return Result("error", err="This profile runs elsewhere. Its shell hooks cannot run on this host.")
        env = child_environ(self.env)
        env["HERMES_HOME"] = str(self.home.path)
        started = time.monotonic()
        try:
            result = spawn.run(argv, cwd=str(self.cwd), env=env, timeout=script.timeout, stop=stop, merge=False,
                               stdin=self._payload(script.event, fields))
        except FileNotFoundError:
            return Result("error", err="command not found")
        except PermissionError:
            return Result("error", err="command not executable")
        except (ValueError, OSError) as error:
            return Result("error", err=str(error))
        elapsed = round(time.monotonic() - started, 3)
        if result.timed_out or result.interrupted:
            return Result("timeout" if result.timed_out else "cancelled", elapsed)
        return Result("exited", elapsed, result.returncode, result.output.decode("utf-8", "replace"),
                      result.stderr.decode("utf-8", "replace"))
