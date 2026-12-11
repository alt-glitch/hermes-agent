"""The doctor's Tool Availability section: every toolset this build has, judged by the tools
package's own availability checks for the CLI surface (main's rows for toolsets this build does not
have, such as kanban or discord, are not printed).
"""

from __future__ import annotations

from collections import defaultdict
from typing import TYPE_CHECKING, Any

from hermes.cli.commands._doctor_facts import Facts
from hermes.cli.commands._doctor_report import Report

if TYPE_CHECKING:
    from hermes.tools.toolsets import Table

SETUP_HINTS = {"image_gen": "(image generation unavailable — check the provider selection and its key or SDK with "
                            "'hermes tools')"}
KEYED_WEB = ("exa", "parallel", "keenable", "firecrawl", "tavily", "perplexity", "searxng", "brave-free")
KEYLESS = "keenable"  # main's keyless tier names whichever ring vendor its process cursor starts at


def refuse_unbuilt(f: Facts) -> None:
    """Every Tool Availability row is built."""


def tool_availability(r: Report, f: Facts) -> None:
    from hermes.tools import SurfaceContext, toolsets
    from hermes.tools.registry import load
    from hermes.tools.types import resolve_ref

    r.section("Tool Availability")
    route = f.view.route
    model: Any = f.section("model")
    ctx = SurfaceContext(platform="cli", model=route.model if route else str(model.get("default") or ""),
                         provider=route.provider if route else str(model.get("provider") or ""), oneshot=False,
                         config=f.view.config, environ={"HERMES_INTERACTIVE": "1", **f.env})
    verdicts: dict[object, bool] = {}
    groups: dict[str, bool] = defaultdict(bool)
    for spec in load().values():
        if spec.available is not None and spec.available not in verdicts:
            try:
                verdicts[spec.available] = bool(resolve_ref(spec.available)(ctx))
            except Exception:
                verdicts[spec.available] = False
        groups[spec.toolset] |= spec.available is None or verdicts[spec.available]
    for name in sorted(n for n, up in groups.items() if up and n != "web"):
        r.ok(name)
    web_ok = True
    if "web" in groups:
        web_ok = groups["web"]
        for capability, detail in _web_rows(f, web_ok):
            (r.ok if web_ok else r.warn)(capability, detail)
    unavailable = sorted(n for n, up in groups.items() if not up and n != "web")
    for name in unavailable:
        r.warn(name, SETUP_HINTS.get(name, "(system dependency not met)"))
    table = toolsets.Table.load()
    enabled = toolsets.platform_toolsets(table, f.view.config.data, "cli")
    if any(name in SETUP_HINTS and name in enabled for name in unavailable) or not web_ok:
        r.issues.append("Run 'hermes setup' to configure missing API keys for full tool access")
    _partly_disabled(r, f, table, enabled)


def _partly_disabled(r: Report, f: Facts, table: Table, enabled: frozenset[str]) -> None:
    """An enabled CLI toolset that `agent.disabled_toolsets` cuts down still reads as available
    above: name the tools it lost and the entries removing them."""
    from hermes.tools import toolsets

    for name, cut in toolsets.stripped(table, f.view.config.data, enabled).items():
        tools = ", ".join(cut.tools)
        r.warn(f"{name} (partly disabled)", f"({tools} removed by agent.disabled_toolsets: {', '.join(cut.by)})")
        r.issues.append(f"{name}: {cut.hint[:1].upper()}{cut.hint[1:]} {tools}")


def _web_rows(f: Facts, ready: bool) -> list[tuple[str, str]]:
    """main names the provider each web capability would use."""
    web = f.section("web")
    rows = []
    for capability, key in (("web search", "search_backend"), ("web extract", "extract_backend")):
        chosen = str(web.get(key) or web.get("backend") or "").strip().lower()
        if not ready:
            rows.append((capability, f"({chosen} selected; provider not configured)" if chosen
                         else "(no provider selected or registered)"))
            continue
        keyed = next((name for name in KEYED_WEB if _keyed(f, name)), "")
        rows.append((capability, f"({chosen or keyed or KEYLESS})"))
    return rows


def _keyed(f: Facts, name: str) -> bool:
    env = {"exa": ("EXA_API_KEY",), "parallel": ("PARALLEL_API_KEY",), "keenable": ("KEENABLE_API_KEY",),
           "firecrawl": ("FIRECRAWL_API_KEY", "FIRECRAWL_API_URL"), "tavily": ("TAVILY_API_KEY",),
           "perplexity": ("PERPLEXITY_API_KEY",), "searxng": ("SEARXNG_URL",),
           "brave-free": ("BRAVE_SEARCH_API_KEY",)}[name]
    return any(f.env_value(var) for var in env)
