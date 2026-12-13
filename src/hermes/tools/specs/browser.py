"""browser_cdp, browser_dialog, browser_exec, browser_vault."""

from collections.abc import Mapping
from typing import Any

from hermes.core.json import JsonObject
from hermes.core.scalars import parse_bool
from hermes.tools.registry.types import SurfaceContext, ToolSpec
from hermes.tools.specs import RenderContext, availability, fragments

_M = "hermes.tools.specs.browser"
_H = "hermes.tools.browser"


def browser_exec_available(ctx: SurfaceContext) -> bool:
    """browser-harness is importable (a core dependency); never launches anything."""
    return availability.browser_harness_available()


def browser_cdp_available(ctx: SurfaceContext) -> bool:
    """Offered only with a static CDP URL: resolving an endpoint over HTTP here would stall every
    surface build on a stale endpoint."""
    return availability.browser_harness_available() and bool(availability.cdp_override(ctx))


def browser_vault_available(ctx: SurfaceContext) -> bool:
    """The vault rides with the browser. Page providers registered by plugins are not modelled."""
    return availability.browser_harness_available() or bool(availability.cdp_override(ctx))


def render_browser_cdp(fn: dict[str, Any], rctx: RenderContext) -> dict[str, Any]:
    if "web_extract" not in rctx.available:
        return fn
    return {**fn, "description": fn.get("description", "") + fragments()["browser"]["cdp_docs_hint"]}


def _lightpanda(ctx: SurfaceContext) -> bool:
    """`browser.engine: lightpanda` in effect: a CDP override, the real profile or a cloud provider
    claims the session first."""
    browser = availability.section(ctx, "browser")
    engine = str(browser.get("engine") or "").strip().lower()
    return (engine == "lightpanda" and not availability.cdp_override(ctx) and not _real_profile(ctx)
            and not str(browser.get("cloud_provider") or "").strip())


def _real_profile(ctx: SurfaceContext) -> bool:
    return parse_bool(availability.section(ctx, "browser").get("use_real_profile", False), False)


def _header(ctx: SurfaceContext, text: dict[str, Any]) -> str:
    if _lightpanda(ctx):
        return text["base"] + text["lightpanda"]
    return text["base"] + (text["vision"] if availability.native_tool_images(ctx) else text["text_only"])


def render_browser_exec(fn: dict[str, Any], rctx: RenderContext) -> dict[str, Any] | None:
    """browser_exec runs host Python, so a session without the terminal must not regain host execution
    through it. The `local` parameter exists only when the user consented to real-profile browsing."""
    if "terminal" not in rctx.available:
        return None
    text = fragments()["browser_exec"]
    desc = _header(rctx.surface, text) + text["digest"]
    fn = {**fn, "description": desc}
    if _real_profile(rctx.surface):
        props = {**fn["parameters"]["properties"], "local": text["local"]}
        fn["parameters"] = {**fn["parameters"], "properties": props}
    detached = text["screenshots_detached"]
    if "vision_analyze" in rctx.available and detached in desc:
        fn["description"] = desc.replace(detached, detached + text["vision_hint"], 1)
    return with_vault_note(fn, rctx)


def with_vault_note(fn: dict[str, Any], rctx: RenderContext) -> dict[str, Any]:
    """The model reads the input tool's description when it decides how to fill a password field; the
    vault's own description is too far away to win that decision, so say it there."""
    if "browser_vault" not in rctx.available:
        return fn
    return {**fn, "description": fn.get("description", "") + fragments()["browser"]["vault_no_password_note"]}


def render_browser_vault(fn: dict[str, Any], rctx: RenderContext) -> dict[str, Any]:
    """Name the concrete input tool for typing the login identifier; it lives in another toolset."""
    if "browser_exec" not in rctx.available:
        return fn
    hint = fragments()["browser"]["vault_input_tool_hint"]
    return {**fn, "description": fn.get("description", "").replace(hint, "`fill_input` inside browser_exec")}


def specs(s: Mapping[str, JsonObject]) -> tuple[ToolSpec, ...]:
    return (
        ToolSpec("browser_cdp", "browser-cdp", s["browser_cdp"], handler=f"{_H}:browser_cdp",
                 available=f"{_M}:browser_cdp_available", render=f"{_M}:render_browser_cdp"),
        ToolSpec("browser_dialog", "browser-cdp", s["browser_dialog"], handler=f"{_H}:browser_dialog",
                 available=f"{_M}:browser_cdp_available"),
        ToolSpec("browser_exec", "browser-use", s["browser_exec"], handler=f"{_H}:browser_exec",
                 available=f"{_M}:browser_exec_available", render=f"{_M}:render_browser_exec"),
        ToolSpec("browser_vault", "browser", s["browser_vault"], handler=f"{_H}:browser_vault",
                 available=f"{_M}:browser_vault_available", render=f"{_M}:render_browser_vault"),
    )
