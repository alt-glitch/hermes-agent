"""The doctor's Tool Availability section: every toolset this build has, judged by the tools
package's own availability checks for the CLI surface (main's rows for toolsets this build does not
have, such as kanban or discord, are not printed).
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from hermes.cli.commands.doctor.facts import Facts
from hermes.cli.commands.doctor.report import Report

if TYPE_CHECKING:
    from hermes.tools.toolsets import Table

SETUP_HINTS = {"image_gen": "(image generation unavailable — check the provider selection and its key or SDK with "
                            "'hermes tools')"}


def refuse_unbuilt(f: Facts) -> None:
    """Every Tool Availability row is built."""


def tool_availability(r: Report, f: Facts) -> None:
    from hermes.tools import SurfaceContext, toolsets
    from hermes.tools.registry import load
    from hermes.tools.registry.types import resolve_ref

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
        for ok, capability, detail in _web_rows(f, groups["web"]):
            (r.ok if ok else r.warn)(capability, detail)
            web_ok &= ok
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


def _web_rows(f: Facts, ready: bool) -> list[tuple[bool, str, str]]:
    """`(ok, capability, detail)`: the vendor the web tools' own ladder picks for each capability (main
    names the provider each would use). The keyless ring is read from its first vendor: a
    conversation starts it anywhere, as main's process does."""
    from hermes.tools.web import Ring, WebSettings, extract_vendor, search_vendor

    raw = f.written.get("web")
    settings = WebSettings(f.section("web"), raw if isinstance(raw, Mapping) else None, f.env, f.path)
    rows = []
    for capability, pick in (("web search", search_vendor), ("web extract", extract_vendor)):
        chosen = pick(settings, Ring(0, ""))
        if isinstance(chosen, str):
            rows.append((False, capability, "(no provider selected or registered)"))
        else:
            rows.append((ready, capability, f"({chosen.name})" if ready
                         else f"({chosen.name} selected; provider not configured)"))
    return rows
