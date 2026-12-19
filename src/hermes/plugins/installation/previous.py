"""What porting a plugin written for `main`'s plugin API to API 1 takes, told to its author.

The previous API was `plugin.yaml` plus `register(ctx)` calling `ctx.register_*`, often importing Hermes' own
modules. This build lists such a plugin and never imports it. `diagnose` reads its manifest with the YAML reader
and its Python with `ast` (still never importing it), and names, for every registration, hook, Hermes import and
manifest key it finds, where it is and what it becomes under API 1, or that API 1 has no counterpart yet. The
words follow the plugin SDK's `PORTING.md`, the guide the report points to.
"""

import ast
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path

from hermes.core.config.yaml import YamlError, parse

NOT_YET = "not in plugin API 1 yet: this part cannot be ported now"

REGISTRATIONS: Mapping[str, str] = {
    "register_tool": "a [[tool]] in plugin.toml (schema in the manifest; handler(args, call: ToolCall))",
    "register_command": "a [[command]] (handler(call: CommandCall) -> str)",
    "register_cli_command": "a [[cli]] (arguments(parser), handler(args, ctx: CliContext) -> int)",
    "register_system_prompt_section": "a [[prompt]] (text, or handler(facts: PromptFacts, plugin))",
    "register_platform": "a [[platform]] whose factory returns a hermes_plugin.platform.Adapter",
    "register_rpc": "an [[rpc]] (handler(params, call: RpcCall)); events via plugin.emit",
    "register_session_env": "an [[env]] (handler(session_id, plugin))",
    "register_auxiliary_task": "a [[task]], called with plugin.complete(task, system, user)",
    "register_skill": "[plugin] skills = \"skills/\"",
    "register_memory_provider": "a [[backend]] of family memory (hermes_plugin.memory.MemoryProvider)",
    "register_automation_blueprint": "a [[blueprint]]",
    "register_provider": "a [[provider]] (id, label, wire, base_url, key_env, models)",
}
HOOKS: Mapping[str, str] = {
    "on_session_start": "session.start", "on_session_finalize": "session.end", "on_session_reset": "session.end",
    "on_session_end": "turn.end (`main` fired it at the end of every turn)", "pre_llm_call": "turn.start",
    "post_llm_call": "turn.end", "pre_api_request": "model.request", "pre_auxiliary_call": "model.request",
    "post_api_request": "model.response", "api_request_error": "model.response",
    "post_auxiliary_call": "model.response", "pre_tool_call": "tool.before (answer Block(reason) or Rewrite(args))",
    "post_tool_call": "tool.after", "transform_tool_result": "tool.after (return the replacement text)",
    "subagent_start": "subagent.start", "subagent_stop": "subagent.end", "pre_approval_request": "approval.request",
    "post_approval_response": "approval.response", "post_curator_run": "curator.end",
    "on_human_input_request": "question.open", "on_human_input_resolved": "question.close",
    "on_session_prompt": "question.open", "on_session_prompt_settled": "question.close",
    "on_stream_start": "stream.start", "on_tool_start": "tool.start",
}
# `main`'s other hooks (its `VALID_HOOKS`), which API 1 has no event for.
OTHER_HOOKS = frozenset({
    "agent_loop_stopped", "gateway_platform_event", "kanban_task_blocked", "kanban_task_claimed",
    "kanban_task_completed", "on_interim_message", "on_kanban_dispatch_tick", "on_kanban_task_updated",
    "on_kanban_worker_exited", "on_kanban_worker_spawned", "on_kanban_worker_stale_claim", "on_room_member_activity",
    "on_session_delete", "on_session_open", "on_skill_lifecycle", "on_stream_delta", "on_stream_end",
    "post_compaction", "post_gateway_admission", "pre_command",
    "pre_gateway_dispatch", "pre_transcription", "pre_verify", "transform_api_error_classification",
    "transform_llm_output", "transform_terminal_output"})
# Hermes modules a previous-API plugin imported, longest prefix first, and what replaces them.
IMPORTS: tuple[tuple[str, str], ...] = (
    ("hermes_cli.config", "plugin.settings / plugin.set_setting (nothing writes the rest of Hermes' config)"),
    ("hermes_cli.auth", "your own tokens in plugin.data_dir (0600), or [plugin] auth with plugin.auth_state"),
    ("hermes_cli.chat_launch", "ctx.hermes in a [[cli]] handler"),
    ("agent.secret_scope", "plugin.secret(name) for a name in [plugin] secrets"),
    ("agent.auxiliary_client", "plugin.complete with a [[task]]"),
    ("agent.redact", "plugin.redact"),
    ("tools.registry", "raise ToolError / return a dict"),
    ("gateway.platforms", "hermes_plugin.platform (Adapter, Inbound, Outbound, SendResult)"),
    ("gateway.config", "hermes_plugin.platform (PlatformSetup)"),
    ("hermes_constants", "plugin.data_dir, plugin.profile, plugin.home"),
    ("hermes_state", "plugin.sessions (get, lineage, delegator, resolve, latest)"),
    ("pm", "plugin.program(\"node\" | \"uv\")"),
)
HERMES_TOP = frozenset({"hermes_cli", "agent", "gateway", "tools", "hermes_state", "hermes_constants", "run_agent",
                        "cron", "pm", "acp_adapter", "utils", "model_tools", "toolsets", "plugins", "hermes_yaml"})
MANIFEST_KEYS: Mapping[str, str] = {
    "requires_env": "[plugin] secrets = [...]",
    "optional_env": "[settings.<key>] with env = ...",
    "config_schema": "[settings.<key>] tables (type, default, label, description, choices, env)",
    "python_dependencies": "[plugin] python = [\"pkg==1.2.3\"] (exact pins)",
    "requires_plugins": NOT_YET, "emits": NOT_YET, "listens": NOT_YET,
}


@dataclass(frozen=True, slots=True)
class Finding:
    where: str  # `file:line`, or `plugin.yaml`
    what: str  # as the old plugin wrote it
    becomes: str

    @property
    def portable(self) -> bool:
        return self.becomes != NOT_YET


def _text(node: ast.expr | None) -> str:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else ""


def _named(call: ast.Call, *keys: str) -> str:
    for keyword in call.keywords:
        if keyword.arg in keys:
            return _text(keyword.value)
    return _text(call.args[0]) if call.args else ""


def _hook(name: str, at: str) -> Finding:
    event = HOOKS.get(name)
    return Finding(at, f"register_hook({name!r})", f"a [[hook]] with event = {event}" if event else NOT_YET)


def _calls(tree: ast.AST, where: str) -> Iterator[Finding]:
    """Each `ctx.register_*` call. A hook registered under a computed name (a loop over a table) is reported
    as every hook name the function holding the call spells out as a string."""
    functions = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef)]

    def spelled(call: ast.Call) -> list[tuple[str, int]]:
        holders = [f for f in functions if f.lineno <= call.lineno <= (f.end_lineno or f.lineno)]
        scope = min(holders, key=lambda f: (f.end_lineno or f.lineno) - f.lineno) if holders else tree
        found = sorted((n.lineno, n.col_offset, n.value) for n in ast.walk(scope) if isinstance(n, ast.Constant)
                       and isinstance(n.value, str) and (n.value in HOOKS or n.value in OTHER_HOOKS))
        return [(value, line) for line, _column, value in found]

    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr.startswith("register_")):
            continue
        method, at = node.func.attr, f"{where}:{node.lineno}"
        if method == "register_hook":
            hook = _named(node, "hook_name", "name", "hook")
            if hook:
                yield _hook(hook, at)
            else:
                yield from (_hook(name, f"{where}:{line}") for name, line in spelled(node))
        else:
            name = _named(node, "name")
            yield Finding(at, f"{method}({name!r})" if name else f"{method}(...)", REGISTRATIONS.get(method, NOT_YET))


def _imports(tree: ast.AST, where: str) -> Iterator[Finding]:
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            modules = [node.module]
        else:
            continue
        for module in modules:
            if module.split(".")[0] not in HERMES_TOP:
                continue
            becomes = next((to for prefix, to in IMPORTS if module == prefix or module.startswith(prefix + ".")),
                           "nothing: a plugin imports only hermes_plugin")
            yield Finding(f"{where}:{node.lineno}", f"import {module}", becomes)


def _manifest(folder: Path) -> Iterator[Finding]:
    for name in ("plugin.yaml", "plugin.yml"):
        try:
            data = parse((folder / name).read_text(encoding="utf-8-sig"))
        except (OSError, YamlError, UnicodeDecodeError):
            continue
        if isinstance(data, dict):
            for key, becomes in MANIFEST_KEYS.items():
                if data.get(key):
                    yield Finding(name, key, becomes)
        return


def diagnose(folder: Path) -> tuple[Finding, ...]:
    """Every part of the previous-API plugin at *folder* that porting has to touch, manifest first, then
    file by file (tests excluded) in line order. Unreadable files are skipped."""
    found = list(_manifest(folder))
    sources = sorted(p for p in folder.rglob("*.py") if not {"tests", "__pycache__"} & set(p.relative_to(folder).parts))
    for source in sources[:200]:
        where = source.relative_to(folder).as_posix()
        try:
            tree = ast.parse(source.read_bytes(), filename=where)
        except (OSError, SyntaxError, ValueError):
            continue
        found.extend(sorted([*_calls(tree, where), *_imports(tree, where)],
                            key=lambda f: int(f.where.rsplit(":", 1)[1])))
    return tuple(found)


def report(folder: Path) -> list[str]:
    """The lines `hermes plugins doctor` prints for the previous-API plugin at *folder* (named by its directory, as
    the previous API named it); the first starts with ERROR."""
    findings = diagnose(folder)
    lines = [f"ERROR: {folder.resolve().name} is written for the previous plugin API (plugin.yaml and register(ctx)); this "
             "Hermes lists it and never imports it.",
             "What porting it to plugin API 1 takes (PORTING.md in the plugin SDK has the steps):"]
    if not findings:
        lines.append("  no registrations found: write plugin.toml with [plugin] id, name, version, api = 1")
    width = min(max((len(f.where) for f in findings), default=0), 28)
    what = min(max((len(f.what) for f in findings), default=0), 44)
    lines += [f"  {f.where:<{width}}  {f.what:<{what}}  -> {f.becomes}" for f in findings]
    portable = sum(f.portable for f in findings)
    lines.append(f"{portable} of {len(findings)} parts have an API 1 counterpart.")
    return lines
