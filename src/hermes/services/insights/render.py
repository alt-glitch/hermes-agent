"""A report as text: the terminal's boxed page (`hermes insights`, the REPL's `/insights`) and the
shorter Markdown a chat app shows. The wording and layout are `main`'s."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from hermes.core.clock import safe_strftime
from hermes.services.insights.pricing import cost_label
from hermes.services.insights.report import DAY_NAMES, Overview, Report, duration

_RULE = "  " + "─" * 56


def _day(at: float | None) -> str:
    return safe_strftime(datetime.fromtimestamp(at), "%b %d") if at else "?"


def _hour(hour: int) -> str:
    return f"{hour % 12 or 12}{'AM' if hour < 12 else 'PM'}"


def _bars(values: tuple[int, ...], width: int) -> list[str]:
    peak = max(values) if values else 1
    if peak == 0:
        return ["" for _ in values]
    return ["█" * max(1, int(v / peak * width)) if v > 0 else "" for v in values]


def _costs(o: Overview, shapes: tuple[str, str, str]) -> list[str]:
    """One line per bucket that is not empty: estimated, included, unknown."""
    values = (cost_label(Decimal(str(o.estimated_cost))) if o.estimated_cost > 0 else "",
              o.included_sessions, o.unknown_sessions)
    return [shape.format(value) for shape, value in zip(shapes, values, strict=True) if value]


def terminal(report: Report) -> str:
    o = report.overview
    if o is None:
        scope = f" (source: {report.source})" if report.source else ""
        return f"  No sessions found in the last {report.days} days{scope}."
    period = f"Last {report.days} days" + (f" ({report.source})" if report.source else "")
    padding = 58 - len(period) - 2
    lines = ["", "  ╔" + "═" * 58 + "╗", "  ║                    📊 Hermes Insights                    ║",
             f"  ║{' ' * (padding // 2)} {period} {' ' * (padding - padding // 2)}║", "  ╚" + "═" * 58 + "╝", ""]
    if o.first_start is not None and o.last_start is not None:
        first, last = (safe_strftime(datetime.fromtimestamp(at), "%b %d, %Y") for at in (o.first_start, o.last_start))
        lines += [f"  Period: {first} — {last}", ""]
    lines += ["  📋 Overview", _RULE,
              f"  Sessions:          {o.sessions:<12}  Messages:        {o.messages:,}",
              f"  Tool calls:        {o.tool_calls:<12,}  User messages:   {o.user_messages:,}",
              f"  Input tokens:      {o.tokens.input:<12,}  Output tokens:   {o.tokens.output:,}",
              f"  Total tokens:      {o.total_tokens:,}"]
    if o.active_seconds > 0:
        lines.append(f"  Active time:       ~{duration(o.active_seconds):<11}  "
                     f"Avg session:     ~{duration(o.active_seconds / o.timed_sessions)}")
    lines += [f"  Avg msgs/session:  {o.messages / o.sessions:.1f}", ""]
    costs = _costs(o, ("  Estimated:          {}",
                       "  Included:           {} session(s) (subscription — no provider invoice)",
                       "  Unknown:            {} session(s) (no pricing data)"))
    if costs:
        lines += ["  💰 Cost", _RULE, *costs, ""]
    if report.models:
        lines += ["  🤖 Models Used", _RULE, f"  {'Model':<30} {'Sessions':>8} {'Tokens':>12}"]
        lines += [f"  {m.model[:28]:<30} {len(m.session_ids):>8} {m.total_tokens:>12,}" for m in report.models]
        lines.append("")
    platforms = report.platforms
    if len(platforms) > 1 or (platforms and platforms[0].platform != "cli"):
        lines += ["  📱 Platforms", _RULE, f"  {'Platform':<14} {'Sessions':>8} {'Messages':>10} {'Tokens':>14}"]
        lines += [f"  {p.platform:<14} {p.sessions:>8} {p.messages:>10,} {p.total_tokens:>14,}" for p in platforms]
        lines.append("")
    lines += _terminal_tools(report)
    lines += _terminal_skills(report)
    lines += _terminal_activity(report)
    if report.notable:
        lines += ["  🏆 Notable Sessions", _RULE]
        lines += [f"  {n.label:<20} {n.value:<18} ({_day(n.started_at)}, {n.session_id})" for n in report.notable]
        lines.append("")
    return "\n".join(lines)


def _terminal_tools(report: Report) -> list[str]:
    if not report.tools:
        return []
    total = sum(n for _, n in report.tools)
    lines = ["  🔧 Top Tools", _RULE, f"  {'Tool':<28} {'Calls':>8} {'%':>8}"]
    lines += [f"  {name:<28} {n:>8,} {n / total * 100 if total else 0:>7.1f}%" for name, n in report.tools[:15]]
    if len(report.tools) > 15:
        lines.append(f"  ... and {len(report.tools) - 15} more tools")
    return [*lines, ""]


def _terminal_skills(report: Report) -> list[str]:
    if not report.skills:
        return []
    lines = ["  🧠 Top Skills", _RULE, f"  {'Skill':<28} {'Loads':>7} {'Edits':>7} {'Last used':>11}"]
    for s in report.skills[:10]:
        last = _day(s.last_used) if s.last_used else "—"
        lines.append(f"  {s.skill[:28]:<28} {s.loads:>7,} {s.edits:>7,} {last:>11}")
    loads, edits = sum(s.loads for s in report.skills), sum(s.edits for s in report.skills)
    return [*lines, f"  Distinct skills: {len(report.skills)}  Loads: {loads:,}  Edits: {edits:,}", ""]


def _terminal_activity(report: Report) -> list[str]:
    act = report.activity
    if act is None:
        return []
    lines = ["  📅 Activity Patterns", _RULE]
    bars = _bars(act.by_day, 15)
    lines += [f"  {day}  {bar:<15} {n}" for day, bar, n in zip(DAY_NAMES, bars, act.by_day, strict=True)]
    lines.append("")
    busy = sorted(range(24), key=lambda h: act.by_hour[h], reverse=True)
    busy = [h for h in busy if act.by_hour[h] > 0][:5]
    if busy:
        lines.append(f"  Peak hours: {', '.join(f'{_hour(h)} ({act.by_hour[h]})' for h in busy)}")
    if act.active_days:
        lines.append(f"  Active days: {act.active_days}")
    if act.best_streak > 1:
        lines.append(f"  Best streak: {act.best_streak} consecutive days")
    return [*lines, ""]


def chat(report: Report) -> str:
    """The shorter form a messaging platform shows (Markdown bold, top five or eight of each list)."""
    o = report.overview
    if o is None:
        return f"No sessions found in the last {report.days} days."
    lines = [f"📊 **Hermes Insights** — Last {report.days} days\n",
             f"**Sessions:** {o.sessions} | **Messages:** {o.messages:,} | **Tool calls:** {o.tool_calls:,}",
             f"**Tokens:** {o.total_tokens:,} (in: {o.tokens.input:,} / out: {o.tokens.output:,})"]
    if o.active_seconds > 0:
        lines.append(f"**Active time:** ~{duration(o.active_seconds)} | "
                     f"**Avg session:** ~{duration(o.active_seconds / o.timed_sessions)}")
    lines.append("")
    costs = _costs(o, ("{} estimated", "{} included (subscription)", "{} unknown"))
    if costs:
        lines += [f"**Cost:** {' | '.join(costs)}", ""]
    if report.models:
        lines.append("**🤖 Models:**")
        lines += [f"  {m.model[:25]} — {len(m.session_ids)} sessions, {m.total_tokens:,} tokens"
                  for m in report.models[:5]]
        lines.append("")
    if len(report.platforms) > 1:
        lines.append("**📱 Platforms:**")
        lines += [f"  {p.platform} — {p.sessions} sessions, {p.messages:,} msgs" for p in report.platforms]
        lines.append("")
    if report.tools:
        total = sum(n for _, n in report.tools)
        lines.append("**🔧 Top Tools:**")
        lines += [f"  {name} — {n:,} calls ({n / total * 100:.1f}%)" for name, n in report.tools[:8]]
        lines.append("")
    if report.skills:
        lines.append("**🧠 Top Skills:**")
        for s in report.skills[:5]:
            suffix = f", last used {_day(s.last_used)}" if s.last_used else ""
            lines.append(f"  {s.skill} — {s.loads:,} loads, {s.edits:,} edits{suffix}")
        lines.append("")
    act = report.activity
    if act is not None:
        day = max(range(7), key=lambda d: act.by_day[d])
        hour = max(range(24), key=lambda h: act.by_hour[h])
        lines.append(f"**📅 Busiest:** {DAY_NAMES[day]}s ({act.by_day[day]} sessions), "
                     f"{_hour(hour)} ({act.by_hour[hour]} sessions)")
        if act.active_days:
            lines.append(f"**Active days:** {act.active_days}")
        if act.best_streak > 1:
            lines.append(f"**Best streak:** {act.best_streak} consecutive days")
    return "\n".join(lines)
