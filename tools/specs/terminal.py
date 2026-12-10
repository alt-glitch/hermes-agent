"""Tool specs: terminal, process_manage. Schemas: ``terminal.json``."""

from tools.spec import ToolSpec, words


def terminal_available() -> bool:
    """The configured terminal backend can run commands; the file tools share this verdict."""
    from tools.terminal_tool import check_terminal_requirements

    return check_terminal_requirements()


FILE_TOOL_NAMES = frozenset({"read_file", "search_files", "patch", "write_file"})
FILE_TOOLS_HINT = (
    " Do not use it to read, search or edit text files (cat, head, tail, sed -n, grep, find, sed -i, echo >, "
    "heredocs): read_file, search_files, patch and write_file do that and are tracked"
)
EXECUTE_CODE_HINT = "; for several files or counts, call them in parallel or loop in execute_code"


def render_terminal(fn, ctx):
    """Steer file work to the file tools only when the session has all of them, and name
    execute_code only when it is there: a terminal-only session keeps the shell as its file route."""
    if not FILE_TOOL_NAMES <= ctx.available:
        return fn
    hint = FILE_TOOLS_HINT + (EXECUTE_CODE_HINT if "execute_code" in ctx.available else "") + "."
    return {**fn, "description": fn.get("description", "") + hint}

def specs(s):
    return (
        ToolSpec(
            name="terminal",
            toolset="terminal",
            schema=s["terminal"],
            handler="tools.terminal_tool:_handle_terminal",
            render="tools.specs.terminal:render_terminal",
            available="tools.specs.terminal:terminal_available",
            emoji="💻",
            max_result_chars=100000,
            deadline_floor="tools.terminal_tool:_terminal_deadline_floor",
            compat_args=words("code notify_on_complete watch_patterns"),
        ),
        ToolSpec(
            name="process_manage",
            toolset="terminal",
            schema=s["process_manage"],
            handler="tools.process_manage_tool:_handle_process",
            emoji="⚙️",
            deadline_floor="terminal_backends.process_registry_wait:process_deadline_floor",
        ),
    )
