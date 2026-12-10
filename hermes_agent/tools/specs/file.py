"""read_file, write_file, patch, search_files. They share the terminal's availability: the file tools
run through the same backend."""
from __future__ import annotations

from typing import Any

from hermes_core import platform

from hermes_agent.tools.specs import RenderContext, family_schemas, fragments
from hermes_agent.tools.types import SurfaceContext, ToolSpec

_M = "hermes_agent.tools.specs.file"
_AVAILABLE = "hermes_agent.tools.specs.terminal:terminal_available"
_OPENAI_PROVIDERS = frozenset({"openai", "openai-chat", "openai-codex", "azure-openai", "codex"})
_OPENAI_SLUGS = ("gpt-", "gpt.", "chatgpt", "codex", "o1", "o3", "o4", "o5")


def is_openai_family_main(ctx: SurfaceContext) -> bool:
    """OpenAI-family mains were trained on the V4A apply_patch dialect. Direct OpenAI providers always
    qualify; elsewhere the model slug decides, closed to the replace-only schema on doubt."""
    provider, model = ctx.provider.strip().lower(), ctx.model.strip().lower()
    if provider in _OPENAI_PROVIDERS:
        return True
    return model.split("/", 1)[-1].startswith(_OPENAI_SLUGS) or "openai/" in model


def render_patch(fn: dict[str, Any], rctx: RenderContext) -> dict[str, Any]:
    """The V4A `patch` parameter rides beside the replace-only shape (either is a whole call, so
    nothing is required)."""
    if not is_openai_family_main(rctx.surface):
        return fn
    v4a = family_schemas("file")["patch@v4a"]
    params = {"type": "object", "properties": {**fn["parameters"]["properties"], "patch": v4a["patch"]}}
    return {**fn, "description": fn["description"] + v4a["description_suffix"], "parameters": params}


def render_search_files(fn: dict[str, Any], rctx: RenderContext) -> dict[str, Any]:
    """Only a macOS host prunes TCC-protected folders, so only its schema says so."""
    if platform.os_family() != "darwin":
        return fn
    return {**fn, "description": fn["description"] + fragments()["search_files_macos"]}


def specs(s: dict[str, Any]) -> tuple[ToolSpec, ...]:
    return (
        ToolSpec("read_file", "file", s["read_file"], handler="hermes_agent.tools.files.read:read_file",
                 available=_AVAILABLE, parallel_safe=True, max_result_chars=100_000),
        ToolSpec("write_file", "file", s["write_file"], handler="hermes_agent.tools.files.write:write_file",
                 available=_AVAILABLE, max_result_chars=100_000),
        ToolSpec("patch", "file", s["patch"], handler="hermes_agent.tools.files.patch:patch",
                 available=_AVAILABLE, render=f"{_M}:render_patch", max_result_chars=100_000),
        ToolSpec("search_files", "file", s["search_files"], handler="hermes_agent.tools.files.search:search_files",
                 available=_AVAILABLE, render=f"{_M}:render_search_files", parallel_safe=True,
                 max_result_chars=100_000),
    )
