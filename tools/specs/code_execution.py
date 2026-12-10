"""Tool specs: execute_code. Schemas: ``code_execution.json``."""

from tools.spec import ToolSpec, words


def render_execute_code(fn, ctx):
    """List only the sandbox tools this session actually has."""
    from tools.code_execution_tool import SANDBOX_ALLOWED_TOOLS, _get_execution_mode, build_execute_code_schema

    return build_execute_code_schema(SANDBOX_ALLOWED_TOOLS & ctx.available, mode=_get_execution_mode())

def specs(s):
    return (
        ToolSpec(
            name="execute_code",
            toolset="code_execution",
            schema=s["execute_code"],
            handler="tools.code_execution_tool:_execute_code_handler",
            render="tools.specs.code_execution:render_execute_code",
            available="tools.code_execution_tool:check_sandbox_requirements",
            emoji="🐍",
            max_result_chars=100000,
            compat_args=words("command"),
            self_checked_args=words("code"),
        ),
    )
