"""read_file, write_file, patch, search_files. They share the terminal's availability: the file tools
run through the same backend."""

import os
from collections.abc import Mapping

from hermes.core import platform
from hermes.core.json import JsonObject, as_object, as_str
from hermes.core.paths import anchored
from hermes.tools.exec.policy import PolicyError, policy
from hermes.tools.registry.rounds import Claim
from hermes.tools.registry.types import SurfaceContext, ToolContext, ToolSpec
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


# The paths each call reads or writes, for the round planner (`hermes.tools.registry.rounds`): readers share,
# a writer conflicts with anything overlapping it, so a read in the same reply never sees a file half written
# (`main` agent/tool_dispatch_helpers.py `_extract_parallel_scope_paths`, c0c14e60b4, cb1e059a98). No claim: the
# call runs alone.

def _claim(raw: object, ctx: ToolContext, *, write: bool) -> tuple[Claim, ...]:
    if not isinstance(raw, str) or not raw.strip():
        return ()
    try:
        where = anchored(raw, ctx.workdir, ctx.environ)
    except (OSError, RuntimeError, ValueError):
        return ()
    return (Claim(os.path.normcase(where), write),)


def read_claims(args: Mapping[str, object], ctx: ToolContext) -> tuple[Claim, ...]:
    return _claim(args.get("path"), ctx, write=False)


def search_claims(args: Mapping[str, object], ctx: ToolContext) -> tuple[Claim, ...]:
    """A search without a path searches the working directory: reserving it beats running every bare search alone."""
    raw = args.get("path")
    return _claim(raw if isinstance(raw, str) and raw.strip() else ".", ctx, write=False)


def _here(ctx: ToolContext) -> bool:
    """The file tools open this computer's files (a local terminal): only then do this host's paths name what they
    edit. Elsewhere (docker, ssh, ...) the peer resolves paths in its own namespace, so a writer runs alone."""
    try:
        return policy(ctx.config, ctx.environ).backend == "local"
    except PolicyError:
        return False


def write_claims(args: Mapping[str, object], ctx: ToolContext) -> tuple[Claim, ...]:
    return _claim(args.get("path"), ctx, write=True) if _here(ctx) else ()


def patch_claims(args: Mapping[str, object], ctx: ToolContext) -> tuple[Claim, ...]:
    """A replace edits its `path`. A V4A patch runs alone: the files it names are known only once it is parsed."""
    body = args.get("patch")
    return () if isinstance(body, str) and body.strip() else write_claims(args, ctx)


def specs(s: Mapping[str, JsonObject]) -> tuple[ToolSpec, ...]:
    return (
        ToolSpec("read_file", "file", s["read_file"], handler="hermes.tools.files.read:read_file",
                 available=terminal_available, parallel_safe=True, claims=read_claims,
                 max_result_chars=100_000),
        ToolSpec("write_file", "file", s["write_file"], handler="hermes.tools.files.write:write_file",
                 available=terminal_available, claims=write_claims, max_result_chars=100_000),
        ToolSpec("patch", "file", s["patch"], handler="hermes.tools.files.patch:patch",
                 available=terminal_available, render=render_patch, claims=patch_claims,
                 max_result_chars=100_000),
        ToolSpec("search_files", "file", s["search_files"], handler="hermes.tools.files.search:search_files",
                 available=terminal_available, render=render_search_files, parallel_safe=True,
                 claims=search_claims, max_result_chars=100_000),
    )
