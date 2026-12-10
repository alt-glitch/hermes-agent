"""Tool specs: clarify, cronjob_manage, delegate_task, memory, session_search, todo_list. Schemas: ``agent.json``."""

from tools.spec import ToolSpec, merge_overrides, words


def handle_clarify(args, **kw):
    from tools.clarify_tool import clarify_tool

    return clarify_tool(args.get("questions"), callback=kw.get("callback"))


def handle_delegate_task(args, **kw):
    from tools.delegate_task_tool import _model_background_value, _strip_model_hidden_task_fields, delegate_task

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


_delegate_limits = merge_overrides("tools.delegate_task_tool:_build_dynamic_schema_overrides")


def render_delegate_task(fn, ctx):
    """Limits follow config; the child-restrictions line names only sibling tools the session has
    (or goes when none apply), so the model never learns vocabulary it cannot use."""
    fn = _delegate_limits(fn, ctx)
    blocked = [t for t in ("clarify", "memory", "cronjob_manage") if t in ctx.available]
    if len(blocked) == 3:
        return fn
    desc = fn.get("description", "")
    # The depth-off variant also names delegate_task itself; it contains the other, so test it first.
    for full, self_named in (("delegate_task, clarify, memory, or cronjob", True), ("clarify, memory, or cronjob", False)):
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
            desc = desc[:start] + desc[desc.index("\n", start) + 1:]
    return {**fn, "description": desc}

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
            available="tools.cronjob_tools:check_cronjob_requirements",
            render=merge_overrides("tools.cronjob_tools:_cronjob_schema_overrides"),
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
            available="tools.memory_tool:check_memory_requirements",
            render=merge_overrides("tools.memory_tool:_build_memory_schema_overrides"),
            emoji="🧠",
            compat_args=words("action content new_text old_text"),
            self_checked_args=words("operations target"),
        ),
        ToolSpec(
            name="session_search",
            toolset="session_search",
            schema=s["session_search"],
            handler="tools.specs.agent:handle_session_search",
            available="tools.session_search_tool:check_session_search_requirements",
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
