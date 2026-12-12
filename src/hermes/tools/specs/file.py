"""read_file, write_file, patch, search_files. They share the terminal's availability: the file tools
run through the same backend."""

from collections.abc import Mapping

from hermes.core import platform
from hermes.core.json import JsonObject, as_object, as_str
from hermes.tools.registry.types import SurfaceContext, ToolSpec
from hermes.tools.specs import RenderContext, family_schemas, fragments
from hermes.tools.specs.terminal import terminal_available

_OPENAI_PROVIDERS = frozenset({"openai", "openai-chat", "openai-codex", "azure-openai", "codex"})
_OPENAI_SLUGS = ("gpt-", "gpt.", "chatgpt", "codex", "o1", "o3", "o4", "o5")


def is_openai_family_main(ctx: SurfaceContext) -> bool:
    """OpenAI-family mains were trained on the V4A apply_patch dialect. Direct OpenAI providers always
    qualify; elsewhere the model slug decides, closed to the replace-only schema on doubt."""
    provider, model = ctx.provider.strip().lower(), ctx.model.strip().lower()
    if provider in _OPENAI_PROVIDERS:
        return True
    return model.split("/", 1)[-1].startswith(_OPENAI_SLUGS) or "openai/" in model


def render_patch(fn: JsonObject, rctx: RenderContext) -> JsonObject:
    """The V4A `patch` parameter rides beside the replace-only shape (either is a whole call, so
    nothing is required)."""
    if not is_openai_family_main(rctx.surface):
        return fn
    v4a = family_schemas("file")["patch@v4a"]
    properties = as_object((as_object(fn.get("parameters")) or {}).get("properties")) or {}
    params: JsonObject = {"type": "object", "properties": {**properties, "patch": v4a["patch"]}}
    return {**fn, "description": (as_str(fn.get("description")) or "") + v4a["description_suffix"],
            "parameters": params}


def render_search_files(fn: JsonObject, rctx: RenderContext) -> JsonObject:
    """Only a macOS host prunes TCC-protected folders, so only its schema says so."""
    if platform.os_family() != "darwin":
        return fn
    return {**fn, "description": (as_str(fn.get("description")) or "") + fragments()["search_files_macos"]}


def specs(s: Mapping[str, JsonObject]) -> tuple[ToolSpec, ...]:
    return (
        ToolSpec("read_file", "file", s["read_file"], handler="hermes.tools.files.read:read_file",
                 available=terminal_available, parallel_safe=True, max_result_chars=100_000),
        ToolSpec("write_file", "file", s["write_file"], handler="hermes.tools.files.write:write_file",
                 available=terminal_available, max_result_chars=100_000),
        ToolSpec("patch", "file", s["patch"], handler="hermes.tools.files.patch:patch",
                 available=terminal_available, render=render_patch, max_result_chars=100_000),
        ToolSpec("search_files", "file", s["search_files"], handler="hermes.tools.files.search:search_files",
                 available=terminal_available, render=render_search_files, parallel_safe=True,
                 max_result_chars=100_000),
    )
