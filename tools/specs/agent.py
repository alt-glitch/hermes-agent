"""Tool specs: clarify, cronjob_manage, delegate_task, memory, session_search, todo_list. Schemas: ``agent.json``."""

import copy
import logging

from tools.spec import ToolSpec, words


def handle_clarify(args, **kw):
    from tools.clarify_tool import clarify_tool

    return clarify_tool(args.get("questions"), callback=kw.get("callback"))


def handle_delegate_task(args, **kw):
    from agent.subagents.spawn import delegate_task
    from tools.delegate_task_tool import _model_background_value, _strip_model_hidden_task_fields

    return delegate_task(
        goal=args.get("goal"),
        context=args.get("context"),
        tasks=_strip_model_hidden_task_fields(args.get("tasks")),
        max_iterations=args.get("max_iterations"),
        role=args.get("role"),
        background=_model_background_value(args, kw.get("parent_agent")),
        output_schema=args.get("output_schema"),
        images=args.get("images"),
        action=args.get("action"),
        subagent_id=args.get("subagent_id"),
        message=args.get("message"),
        parent_agent=kw.get("parent_agent"),
    )


def handle_memory(args, **kw):
    from tools.memory_tool import memory_tool

    return memory_tool(
        action=args.get("action", ""),
        target=args.get("target"),
        store=kw.get("store"),
        **{k: args.get(k) for k in ("content", "old_text", "new_text", "operations")},
    )


def handle_session_search(args, **kw):
    from tools.session_search_tool import session_search

    return session_search(
        query=args.get("query") or "",
        limit=args.get("limit"),
        window=args.get("window", 5),
        detail=args.get("detail", "adaptive"),
        db=kw.get("db"),
        current_session_id=kw.get("current_session_id"),
        **{
            k: args.get(k)
            for k in (
                "role_filter",
                "session_id",
                "around_message_id",
                "sort",
                "profile",
                "after",
                "before",
                "exclude_session_ids",
            )
        },
    )


def handle_todo_list(args, **kw):
    from tools.todo_tool import todo_tool

    return todo_tool(todos=args.get("todos"), merge=args.get("merge", False), store=kw.get("store"))


def _build_top_level_description(*, independent_completions=None) -> str:
    """delegate_task description: ONLY guidance stated nowhere else in the schema
    (limits live in the 'tasks' parameter description, rebuilt per get_definitions())."""
    from agent.subagents.config import _get_max_spawn_depth, _get_orchestrator_enabled

    try:
        orchestration_available = _get_max_spawn_depth() >= 2 and _get_orchestrator_enabled()
    except Exception:
        orchestration_available = False
    # Mention recursion only where it's actually available. send_message is deliberately not named (gateway-internal
    # vocabulary); model_tools session-filters the list to tools the session has.
    if orchestration_available:
        restrictions_rule = (
            "- Children cannot call clarify, memory, or cronjob.\n"
            f"- Children can themselves delegate while depth remains (max_spawn_depth={_get_max_spawn_depth()}); the "
            "runtime derives this from depth automatically.\n"
        )
    else:
        restrictions_rule = "- Children cannot call delegate_task, clarify, memory, or cronjob.\n"
    from agent.subagents.config import _get_independent_completions

    if independent_completions is None:
        independent_completions = _get_independent_completions()
    delivery = _DELIVERY_INDEPENDENT if independent_completions else _DELIVERY_JOINED
    return _DESCRIPTION_HEAD.format(delivery=delivery) + restrictions_rule + _DESCRIPTION_TAIL


# The independent variant states the dispatch-time choice and its cost: a parent that meant to answer once but left
# tasks ungrouped is woken per result and spends a filler turn on each.
_DELIVERY_JOINED = " (one message per call)"
_DELIVERY_INDEPENDENT = (
    ", one message per `group`. Choose at dispatch: if you will respond only once ALL tasks are done, give every "
    "task the same `group`; give a task its own `group` only when you will act on its result the moment it lands, "
    "because each separate result re-enters alone and costs a turn"
)

_DESCRIPTION_DELIVERY = (
    "Sessions without a later-result consumer (including one-shot CLI and cron) join parallel children "
    "and return results in this tool call. "
    "Otherwise runs in the background: dispatch returns live transcript paths and results re-enter "
    "as a new message when subagents finish{delivery}. Background results are delivered only "
    "BETWEEN your turns: finish whatever does not depend on them, then give a one-line status and END YOUR TURN. Never "
    "wait or poll on transcripts, artifact files, or CI for a child.\n\n"
)
_ONESHOT_DESCRIPTION_DELIVERY = "Parallel children are joined and their results return in this tool call.\n\n"
_DESCRIPTION_HEAD = (
    "Spawn isolated subagents. Each gets its own conversation, terminal session, and toolset, and only its final "
    "summary returns to you.\n\n"
    + _DESCRIPTION_DELIVERY
    + "USE FOR: reasoning-heavy subtasks, work that would flood your context, or independent parallel workstreams.\n"
    "DO NOT USE FOR (use these instead):\n"
    "- Mechanical multi-step work with no reasoning needed -> execute_code\n"
    "- A single tool call -> call the tool directly\n"
    "- Tasks needing user interaction -> subagents cannot ask questions\n"
    "- Durable work that must survive this session -> cronjob or terminal(background=True, notify=True, "
    "persist_on_release=True); /stop, /new, or process exit halts running subagents (whole tree); each returns an "
    "'interrupted' completion with partial output.\n\n"
    "RULES:\n"
    "- Children know nothing of this conversation: pass everything needed via 'context', including any required "
    'output language, tone, or style (e.g. "respond in Chinese").\n'
    '- Child summaries are SELF-REPORTS, not verified facts: a child claiming "uploaded successfully" or '
    '"file written" may be wrong. For external side effects (uploads, remote writes, publishing), require a '
    "verifiable handle (URL, ID, absolute path) and verify it yourself before telling the user the operation "
    "succeeded.\n"
    "- Children cannot close tracked work: a child asked to close it returns findings instead; "
    "the parent applies the transition.\n"
)
_DESCRIPTION_TAIL = (
    "- Children inherit the parent model unless pinned via delegation.provider / delegation.model in config.yaml."
)


def _delegate_limits(fn: dict) -> dict:
    """The description and ``tasks`` limits for the user's delegation config."""
    from agent.subagents import config as delegate_tool_config
    from agent.subagents.config import _get_independent_completions, _get_max_concurrent_children

    independent_completions = _get_independent_completions()
    overrides_params = {**fn["parameters"]}
    # Copy properties so the static schema dict is never mutated.
    overrides_params["properties"] = {k: dict(v) for k, v in fn["parameters"]["properties"].items()}
    tasks = overrides_params["properties"]["tasks"]
    tasks["maxItems"] = _get_max_concurrent_children()
    if independent_completions:
        tasks["items"] = {**tasks["items"], "required": ["goal", "group"]}
    else:
        tasks["items"] = {
            **tasks["items"],
            "properties": {k: v for k, v in tasks["items"]["properties"].items() if k != "group"},
        }

    # The active delegation provider's per-task parameters and guidance (delegation.backend; none for the
    # built-in default). Built from config with the rest of the definition, never per turn.
    from agent.subagents.routes import schema_extension

    extra_params, addendum = schema_extension(delegate_tool_config._load_config())
    if extra_params:
        tasks = overrides_params["properties"]["tasks"]
        tasks["items"] = {**tasks["items"], "properties": {**tasks["items"]["properties"], **extra_params}}
    description = _build_top_level_description(independent_completions=independent_completions)
    return {
        **fn,
        "description": f"{description}\n{addendum}" if addendum else description,
        "parameters": overrides_params,
    }


def render_delegate_task(fn, ctx):
    """Limits follow config; the child-restrictions line names only sibling tools the session has
    (or goes when none apply), so the model never learns vocabulary it cannot use."""
    fn = _delegate_limits(fn)
    blocked = [t for t in ("clarify", "memory", "cronjob_manage") if t in ctx.available]
    if len(blocked) == 3:
        return fn
    desc = fn.get("description", "")
    # The depth-off variant also names delegate_task itself; it contains the other, so test it first.
    for full, self_named in (
        ("delegate_task, clarify, memory, or cronjob", True),
        ("clarify, memory, or cronjob", False),
    ):
        if full in desc:
            break
    else:
        return fn
    if blocked:
        names = (["delegate_task"] if self_named else []) + blocked
        replacement = " or ".join(names) if len(names) <= 2 else ", ".join(names[:-1]) + ", or " + names[-1]
        desc = desc.replace(full, replacement)
    else:
        start = desc.find("- Children cannot call " + full)
        if start != -1:
            desc = desc[:start] + desc[desc.index("\n", start) + 1 :]
    return {**fn, "description": desc}


def cronjob_available() -> bool:
    """Available in interactive CLI mode, gateway/messaging platforms, and cron runs (the
    scheduler is internal; no crontab needed). Flags must be explicitly truthy via
    ``env_var_enabled``. An external cron worker has the presence vars stripped from its env, so
    the cron session marker keeps ``cron.allow_agent_scheduling`` meaningful there."""
    from gateway.session_context import get_session_env
    from utils import env_var_enabled, is_truthy_value

    return (
        env_var_enabled("HERMES_INTERACTIVE")
        or env_var_enabled("HERMES_GATEWAY_SESSION")
        or env_var_enabled("HERMES_EXEC_ASK")
        or is_truthy_value(get_session_env("HERMES_CRON_SESSION", ""))
    )


def render_cronjob_manage(fn, ctx):
    """The ``script`` path hint names the ACTIVE profile's home: one gateway process serves every
    profile, so a path fixed at import would name the launch profile's."""
    from hermes_constants import display_hermes_home

    params = copy.deepcopy(fn["parameters"])
    params["properties"]["script"]["description"] = (
        "Optional script run each tick; stdout is injected into the agent's prompt as context (with no_agent=True "
        f"the script IS the job). Relative paths resolve under {display_hermes_home()}/scripts/; .sh/.bash via bash, "
        "else Python. On update, '' clears."
    )
    return {**fn, "parameters": params}


def get_builtin_memory_config(config: dict | None = None) -> dict:
    """Normalized ``memory`` config section ({} when missing/malformed → flags default to
    enabled). ``agent_init`` reads the same section so availability and store cannot diverge."""
    if config is None:
        try:
            from hermes_cli.config import load_config_readonly
            config = load_config_readonly()
        except Exception:
            logging.getLogger(__name__).debug("Could not read memory config for availability", exc_info=True)
            return {}
    section = config.get("memory") if isinstance(config, dict) else None
    return section if isinstance(section, dict) else {}


def get_builtin_memory_store_flags(config: dict | None = None) -> tuple[bool, bool]:
    """Return ``(memory_enabled, user_profile_enabled)`` from resolved config."""
    from utils import is_truthy_value

    section = get_builtin_memory_config(config)
    return (
        is_truthy_value(section.get("memory_enabled"), default=True),
        is_truthy_value(section.get("user_profile_enabled"), default=True),
    )


def check_memory_requirements() -> bool:
    """The built-in tool is available while either store is enabled."""
    flags = get_builtin_memory_store_flags()
    return flags[0] or flags[1]


# Schema text when only one built-in store is enabled: (target description, TARGETS replacement).
_SINGLE_TARGET_TEXT = {
    ("memory",): ("The enabled built-in store: 'memory' for personal notes.",
                  "TARGET: only 'memory' is enabled for personal notes (environment, conventions, "
                  "tool quirks, lessons)."),
    ("user",): ("The enabled built-in store: 'user' for user profile.",
                "TARGET: only 'user' is enabled for user profile facts (name, role, preferences, style).")}


def render_memory(fn, ctx=None):
    """Advertise only the enabled stores as targets."""
    flags = get_builtin_memory_store_flags()
    targets = [t for t, on in zip(("memory", "user"), flags) if on]
    parameters = copy.deepcopy(fn["parameters"])
    target_schema, description = parameters["properties"]["target"], fn["description"]
    target_schema["enum"] = targets
    if narrowed := _SINGLE_TARGET_TEXT.get(tuple(targets)):
        target_schema["description"], replacement = narrowed
        description = description.replace(
            "TARGETS: 'user' = who the user is (name, role, preferences, style). 'memory' = your "
            "notes (environment, conventions, tool quirks, lessons).", replacement)
    return {**fn, "description": description, "parameters": parameters}


def session_search_available() -> bool:
    """Needs the profile home the SQLite state database lives in."""
    from hermes_constants import get_hermes_home

    return get_hermes_home().expanduser().exists()


def specs(s):
    return (
        ToolSpec(
            name="clarify",
            toolset="clarify",
            schema=s["clarify"],
            handler="tools.specs.agent:handle_clarify",
            emoji="❓",
            self_checked_args=words("questions"),
        ),
        ToolSpec(
            name="cronjob_manage",
            toolset="cronjob",
            schema=s["cronjob_manage"],
            handler="tools.cronjob_tools:_cronjob_handler",
            available="tools.specs.agent:cronjob_available",
            render="tools.specs.agent:render_cronjob_manage",
            emoji="⏰",
            compat_args=words(
                "attach_to_session catch_up context_from continuity deliver enabled_toolsets failure_deliver grace_minutes include_disabled job_id monitor_script monitor_url name no_agent paused_reason pinned prompt reason repeat schedule script skill skills timezone workdir wrap_response"
            ),
        ),
        ToolSpec(
            name="delegate_task",
            toolset="delegation",
            schema=s["delegate_task"],
            handler="tools.specs.agent:handle_delegate_task",
            render="tools.specs.agent:render_delegate_task",
            emoji="🔀",
            compat_args=words("context goal images max_iterations output_schema role"),
        ),
        ToolSpec(
            name="memory",
            toolset="memory",
            schema=s["memory"],
            handler="tools.specs.agent:handle_memory",
            available="tools.specs.agent:check_memory_requirements",
            render="tools.specs.agent:render_memory",
            emoji="🧠",
            compat_args=words("action content new_text old_text"),
            self_checked_args=words("operations target"),
        ),
        ToolSpec(
            name="session_search",
            toolset="session_search",
            schema=s["session_search"],
            handler="tools.specs.agent:handle_session_search",
            available="tools.specs.agent:session_search_available",
            emoji="🔍",
        ),
        ToolSpec(
            name="todo_list",
            toolset="todo",
            schema=s["todo_list"],
            handler="tools.specs.agent:handle_todo_list",
            emoji="📋",
        ),
    )
