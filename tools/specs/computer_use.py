"""Tool specs: computer_use. Schemas: ``computer_use.json``."""

from tools.spec import ToolSpec, words


def handle_computer_use(args, **kw):
    from tools.computer_use_tool import handle_computer_use

    return handle_computer_use(args, **kw)


def specs(s):
    return (
        ToolSpec(
            name="computer_use",
            toolset="computer_use",
            schema=s["computer_use"],
            handler="tools.specs.computer_use:handle_computer_use",
            available="tools.computer_use.tool:check_computer_use_requirements",
            summary="Universal desktop control via cua-driver (macOS, Windows, Linux). Works with any tool-capable model (Anthropic, OpenAI, OpenRouter, local vLLM, etc.). Background computer-use: does NOT steal the user's cursor or keyboard focus.",
        ),
    )
