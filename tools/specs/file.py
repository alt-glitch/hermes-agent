"""Tool specs: read_file, write_file, patch, search_files. Schemas: ``file.json``."""

from tools.spec import ToolSpec, words


def render_patch(fn, ctx):
    """OpenAI-family mains were trained on the V4A apply_patch dialect: they get the ``patch``
    parameter beside the replace-only shape (either is a whole call, so nothing is required)."""
    if not is_openai_family_main():
        return fn
    from tools.specs import family_schemas

    v4a = family_schemas("file")["patch@v4a"]
    params = {"type": "object", "properties": {**fn["parameters"]["properties"], "patch": v4a["patch"]}}
    return {**fn, "description": fn["description"] + v4a["description_suffix"], "parameters": params}


def render_search_files(fn, ctx):
    """Only a macOS host prunes TCC-protected folders, so only its schema says so."""
    from hermes_platform.host import facts

    if facts.os_family() != "darwin":
        return fn
    return {**fn, "description": fn["description"] + MACOS_SEARCH_NOTE}


def is_openai_family_main() -> bool:
    """Direct OpenAI providers always qualify; on aggregators the model slug decides (gpt-*, the
    o-series, codex). Family-coarse on purpose, and closed to the replace-only schema on doubt."""
    try:
        from agent.auxiliary_client import _read_main_model, _read_main_provider

        provider = (_read_main_provider() or "").strip().lower()
        model = (_read_main_model() or "").strip().lower()
    except Exception:
        return False
    if provider in {"openai", "openai-chat", "openai-codex", "azure-openai", "codex"}:
        return True
    slug = model.split("/", 1)[-1]
    return slug.startswith(("gpt-", "gpt.", "chatgpt", "codex", "o1", "o3", "o4", "o5")) or "openai/" in model


MACOS_SEARCH_NOTE = (
    " On macOS, broad searches above the user home automatically skip TCC-protected folders (Desktop, "
    "Documents, Downloads, Library, Movies, Music, Pictures); target one directly when access is intentional."
)

def specs(s):
    return (
        ToolSpec(
            name="read_file",
            toolset="file",
            schema=s["read_file"],
            handler="tools.file_tools:_handle_read_file",
            available="tools.specs.terminal:terminal_available",
            emoji="📖",
            max_result_chars=100000,
        ),
        ToolSpec(
            name="write_file",
            toolset="file",
            schema=s["write_file"],
            handler="tools.file_tools:_handle_write_file",
            available="tools.specs.terminal:terminal_available",
            emoji="✍️",
            max_result_chars=100000,
            compat_args=words("cross_profile"),
            self_checked_args=words("content path"),
        ),
        ToolSpec(
            name="patch",
            toolset="file",
            schema=s["patch"],
            handler="tools.file_tools:_handle_patch",
            available="tools.specs.terminal:terminal_available",
            render="tools.specs.file:render_patch",
            emoji="🔧",
            max_result_chars=100000,
            compat_args=words("cross_profile mode patch"),
        ),
        ToolSpec(
            name="search_files",
            toolset="file",
            schema=s["search_files"],
            handler="tools.file_tools:_handle_search_files",
            render="tools.specs.file:render_search_files",
            available="tools.specs.terminal:terminal_available",
            emoji="🔎",
            max_result_chars=100000,
            self_checked_args=words("pattern"),
        ),
    )
