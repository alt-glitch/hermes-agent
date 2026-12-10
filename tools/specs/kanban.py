"""Tool specs: kanban_show, kanban_list, kanban_complete, kanban_block, kanban_schedule, kanban_request_review, kanban_request_changes, kanban_heartbeat, kanban_comment, kanban_attach, kanban_attach_url, kanban_attachments, kanban_create, kanban_unblock, kanban_link. Schemas: ``kanban.json``."""

import os

from tools.spec import ToolSpec, words


def _profile_has_kanban_toolset() -> bool:
    from tools.kanban_toolset_context import kanban_toolset_requested

    requested = kanban_toolset_requested()
    if requested:
        return True
    try:
        from hermes_cli.config import load_config

        config = load_config()
        # Preserve the legacy profile-wide opt-in for callers using bundles.
        if "kanban" in (config.get("toolsets") or []):
            return True
        if requested is not None:
            # Never borrow another platform's opt-in during schema assembly.
            return False
        # Offer-time skill discovery has no platform selection. A saved opt-in
        # makes the playbook relevant; actual schemas still use the scope above.
        from tools.toolsets import _get_platform_tools

        platforms = config.get("platform_toolsets") or {}
        return any(
            "kanban" in _get_platform_tools(config, platform, include_default_mcp_servers=False)
            for platform, names in platforms.items() if isinstance(names, list)
        )
    except Exception:
        return False


def _visible(*, to_env_worker: bool) -> bool:
    """Availability core: never for delegate children; dispatcher-spawned env workers
    (HERMES_KANBAN_TASK) per flag; else the profile toolset decides."""
    from tools.toolsets import _is_delegated_child_context, _is_dispatcher_owned_worker

    if _is_delegated_child_context():
        return False
    if os.environ.get("HERMES_KANBAN_TASK") and _is_dispatcher_owned_worker():
        return to_env_worker
    return _profile_has_kanban_toolset()


def _check_kanban_mode() -> bool:
    """Lifecycle tools: dispatcher workers + profiles with the ``kanban`` toolset."""
    return _visible(to_env_worker=True)


def _check_kanban_orchestrator_mode() -> bool:
    """Board-routing tools (kanban_list, kanban_unblock): hidden from task workers."""
    return _visible(to_env_worker=False)


def specs(s):
    return (
        ToolSpec(
            name="kanban_show",
            toolset="kanban",
            schema=s["kanban_show"],
            handler="tools.kanban_tools:_handle_show",
            available="tools.specs.kanban:_check_kanban_mode",
            emoji="📋",
        ),
        ToolSpec(
            name="kanban_list",
            toolset="kanban",
            schema=s["kanban_list"],
            handler="tools.kanban_tools:_handle_list",
            available="tools.specs.kanban:_check_kanban_orchestrator_mode",
            emoji="📋",
        ),
        ToolSpec(
            name="kanban_complete",
            toolset="kanban",
            schema=s["kanban_complete"],
            handler="tools.kanban_tools:_handle_complete",
            available="tools.specs.kanban:_check_kanban_mode",
            emoji="✔",
        ),
        ToolSpec(
            name="kanban_block",
            toolset="kanban",
            schema=s["kanban_block"],
            handler="tools.kanban_tools:_handle_block",
            available="tools.specs.kanban:_check_kanban_mode",
            emoji="⏸",
            self_checked_args=words("reason"),
        ),
        ToolSpec(
            name="kanban_schedule",
            toolset="kanban",
            schema=s["kanban_schedule"],
            handler="tools.kanban_tools:_handle_schedule",
            available="tools.specs.kanban:_check_kanban_mode",
            emoji="⏰",
        ),
        ToolSpec(
            name="kanban_request_review",
            toolset="kanban",
            schema=s["kanban_request_review"],
            handler="tools.kanban_tools:_handle_request_review",
            available="tools.specs.kanban:_check_kanban_mode",
            emoji="👀",
            self_checked_args=words("summary"),
        ),
        ToolSpec(
            name="kanban_request_changes",
            toolset="kanban",
            schema=s["kanban_request_changes"],
            handler="tools.kanban_tools:_handle_request_changes",
            available="tools.specs.kanban:_check_kanban_mode",
            emoji="↩",
            self_checked_args=words("reason"),
        ),
        ToolSpec(
            name="kanban_heartbeat",
            toolset="kanban",
            schema=s["kanban_heartbeat"],
            handler="tools.kanban_tools:_handle_heartbeat",
            available="tools.specs.kanban:_check_kanban_mode",
            emoji="💓",
        ),
        ToolSpec(
            name="kanban_comment",
            toolset="kanban",
            schema=s["kanban_comment"],
            handler="tools.kanban_tools:_handle_comment",
            available="tools.specs.kanban:_check_kanban_mode",
            emoji="💬",
            self_checked_args=words("body task_id"),
        ),
        ToolSpec(
            name="kanban_attach",
            toolset="kanban",
            schema=s["kanban_attach"],
            handler="tools.kanban_tools:_handle_attach",
            available="tools.specs.kanban:_check_kanban_mode",
            emoji="📎",
            self_checked_args=words("content_base64 filename"),
        ),
        ToolSpec(
            name="kanban_attach_url",
            toolset="kanban",
            schema=s["kanban_attach_url"],
            handler="tools.kanban_tools:_handle_attach_url",
            available="tools.specs.kanban:_check_kanban_mode",
            emoji="📎",
            compat_args=words("title"),
            self_checked_args=words("url"),
        ),
        ToolSpec(
            name="kanban_attachments",
            toolset="kanban",
            schema=s["kanban_attachments"],
            handler="tools.kanban_tools:_handle_attachments",
            available="tools.specs.kanban:_check_kanban_mode",
            emoji="📎",
        ),
        ToolSpec(
            name="kanban_create",
            toolset="kanban",
            schema=s["kanban_create"],
            handler="tools.kanban_tools:_handle_create",
            available="tools.specs.kanban:_check_kanban_mode",
            emoji="➕",
            compat_args=words("project_id session_id"),
            self_checked_args=words("assignee title"),
        ),
        ToolSpec(
            name="kanban_unblock",
            toolset="kanban",
            schema=s["kanban_unblock"],
            handler="tools.kanban_tools:_handle_unblock",
            available="tools.specs.kanban:_check_kanban_orchestrator_mode",
            emoji="▶",
            self_checked_args=words("task_id"),
        ),
        ToolSpec(
            name="kanban_link",
            toolset="kanban",
            schema=s["kanban_link"],
            handler="tools.kanban_tools:_handle_link",
            available="tools.specs.kanban:_check_kanban_mode",
            emoji="🔗",
            self_checked_args=words("child_id parent_id"),
        ),
    )
