"""A tool call a script makes: the sandbox allow-list, the per-call budget, then the same `run_tool` a
direct call takes (argument repair, the approval gate, the handler), against the conversation's
surface. Refusals cost nothing from the budget; every dispatched call is logged, and its error (if
the result carries one) is reported in the execute_code result."""

import json
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from types import MappingProxyType

from hermes.model import ToolCall
from hermes.tools import registry
from hermes.tools.registry.dispatch import run, tool_error
from hermes.tools.registry.surface import ToolSurface
from hermes.tools.registry.types import ToolContext

logger = logging.getLogger(__name__)

SANDBOX_TOOLS = frozenset({"web_search", "web_extract", "read_file", "write_file", "search_files", "patch", "terminal"})
# Terminal options that need a session the script does not have.
_FOREGROUND_ONLY = ("background", "pty", "notify", "notify_on_complete", "watch_patterns", "heartbeat",
                    "persist_on_release")


def sandbox_tools(ctx: ToolContext) -> frozenset[str]:
    """The sandbox tools this conversation offers (a disabled toolset's tools are not among them: main
    f75b1d21b4, 812b6f0f40); every one when no surface is known (a host that calls the handler directly)."""
    if ctx.tools is None:
        return SANDBOX_TOOLS
    return SANDBOX_TOOLS & (ctx.tools.names | ctx.tools.deferred)


def _surface(ctx: ToolContext, tools: frozenset[str]) -> ToolSurface:
    """The conversation's surface, or one holding just the sandbox tools when the host keeps none."""
    if ctx.tools is not None:
        return ctx.tools
    table = registry.load()
    specs = {name: table[name] for name in sorted(tools) if name in table}
    definitions = tuple({"type": "function", "function": {**spec.schema, "name": name}} for name, spec in specs.items())
    return ToolSurface(tools=definitions, reachable=definitions, specs=MappingProxyType(specs),
                       registered=frozenset(table))


def _error_of(result: str) -> str:
    if not result.startswith("{") or '"error"' not in result:
        return ""
    try:
        body = json.loads(result)
    except ValueError:
        return ""
    error = body.get("error") if isinstance(body, dict) else None
    return str(error)[:300] if error else ""


@dataclass(slots=True)
class Calls:
    """One cell's calls: the budget left and the failures to report."""

    ctx: ToolContext
    tools: frozenset[str]
    limit: int
    made: int = 0
    errors: list[dict[str, str]] = field(default_factory=list)

    def __call__(self, tool: str, args: object) -> str:
        if tool not in self.tools:
            available = ", ".join(sorted(self.tools))
            return tool_error(f"Tool '{tool}' is not available in execute_code. Available: {available}")
        if self.made >= self.limit:
            return tool_error(f"Tool call limit reached ({self.limit}). No more tool calls allowed in this execution.")
        if isinstance(args, dict):  # a stub sends None for every argument the script left out
            args = {k: v for k, v in args.items()
                    if v is not None and not (tool == "terminal" and k in _FOREGROUND_ONLY)}
        result = self._run(tool, args)
        self.made += 1
        if (error := _error_of(result)) and len(self.errors) < 5:
            self.errors.append({"tool": tool, "error": error})
        return result

    def submit(self, tool: str, args: object, reply: Callable[[str], None]) -> None:
        """The kernel's interface: answered inline, one call at a time, as main's execute_code does."""
        reply(self(tool, args))

    def waited(self) -> float:
        """Never: a call answered inline holds the kernel's loop, so the deadline is not read while it runs."""
        return 0.0

    def expired(self) -> None:
        """Nothing to stop: an inline call has ended before the deadline is read."""

    def _run(self, tool: str, args: object) -> str:
        try:
            arguments = json.dumps(args if isinstance(args, dict) else {}, ensure_ascii=False)
            call = ToolCall(f"code_{uuid.uuid4().hex[:12]}", tool, arguments)
            scripted = replace(self.ctx, programmatic=True, pictures=False)   # code reads text, never pixels
            return run(call, _surface(self.ctx, self.tools), scripted).outcome.content
        except Exception as exc:  # a call that cannot run answers the script; the cell goes on
            logger.error("Tool call failed in sandbox: %s", exc, exc_info=True)
            return tool_error(str(exc))
