"""`/status`, `/config`, `/usage`: what a user reads about the running conversation, in main's words.

The surface says what only it knows (`Facts`: the route the conversation runs on, its toolsets,
when the chat started, the context the last request used); the stored row says the rest (title,
created and last activity, the tokens and calls summed over the conversation's lineage).
"""

import sqlite3
import time
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any, Protocol

from hermes.agent.compaction import rough_rows
from hermes.core.text import sanitize_display_text
from hermes.plugins import plugin_table
from hermes.slash.dispatch import not_built
from hermes.slash.reply import Call, Host, Reply
from hermes.tools.exec.egress import report
from hermes.tools.toolsets import Facts as ToolFacts
from hermes.tools.toolsets import list_text, selection

if TYPE_CHECKING:
    from hermes.agent import ContextBreakdown
    from hermes.core.i18n import Strings
    from hermes.store.catalog import SessionRow
    from hermes.tools.registry.surface import ToolSurface
    from hermes.tools.toolsets import Selection

_STAMP = "%Y-%m-%d %H:%M"
_APPROVAL_MODES = ("manual", "smart", "off")


@dataclass(frozen=True, slots=True)
class Facts:
    """The running conversation as its surface sees it."""

    model: str
    provider: str
    base_url: str
    api_key: str
    toolsets: tuple[str, ...]          # enabled, in order
    started: float                     # wall clock when the chat started
    context_tokens: int | None         # what the last request used; None before the first
    context_length: int
    estimated: bool                    # context_tokens holds a local estimate
    prompt_tokens: int                 # the last request's prompt
    max_turns: int | None              # None: no limit
    verbose: bool
    messages: int                      # transcript rows, the system prompt excluded
    compressions: int                  # compactions in this chat
    threshold: int = 0                 # the request size that compacts the conversation; 0 unknown
    window_mark: str = ""              # where the window came from: "pinned" (config), "fallback" (a default)


class Reports(Host, Protocol):
    def facts(self) -> Facts: ...


def _row(call: Call[Host]) -> SessionRow | None:
    """The stored conversation, or None before its first message."""

    from hermes.store import StoreError
    from hermes.store.catalog import Catalog
    from hermes.store.sessions import inspect_history

    session_id = call.host.session_id
    if not session_id:
        return None
    try:
        with inspect_history(call.host.home.path) as reader:
            return None if reader is None else Catalog(reader.db).get(session_id)
    except (sqlite3.Error, StoreError):
        return None


# --- /status ---------------------------------------------------------------------------------------

def status(call: Call[Reports]) -> Reply:
    """Session id, home, title, route, reasoning, approvals, context, times, tokens, running."""
    t, host, facts, row = call.host.strings, call.host, call.host.facts(), _row(call)
    created = datetime.fromtimestamp(row.started_at if row else facts.started)
    last = datetime.fromtimestamp(row.last_active_at) if row and row.last_active_at else created
    tokens = (row.input_tokens + row.output_tokens + row.cache_read_tokens + row.cache_write_tokens) if row else 0
    lines = [t("cli.session.status_title"), "", f"Session ID: {host.session_id or ''}", f"Path: {_shown(call)}"]
    title = (row.title or "").strip() if row else str(host.setting("pending_title") or "").strip()
    if title:
        lines.append(f"Title: {title}")
    lines.append(f"Model: {facts.model or '(unknown)'} ({facts.provider or 'unknown'})")
    for label, value in ((t("cli.session.label_reasoning"), _reasoning(call)),
                         (t("cli.session.label_approvals"), _approvals(host.config)),
                         (t("cli.session.label_context"), _context(call, facts))):
        if value:
            lines.append(t("cli.shared.label_value", label=label, value=value))
    lines += [f"Created: {created.strftime(_STAMP)}", f"Last Activity: {last.strftime(_STAMP)}",
              f"Tokens: {tokens:,}", f"Agent Running: {'Yes' if host.busy else 'No'}"]
    return Reply.say(*lines, *report.status_section(host.home.path, host.environ, host.config), word_wrap=True)


def status_app(call: Call[Reports]) -> Reply:
    """`/status` in the terminal UI and the desktop: `main`'s `session.status` (`tui_gateway`), the
    REPL's facts without the reasoning, approvals and context rows."""
    host, facts, row = call.host, call.host.facts(), _row(call)
    created = datetime.fromtimestamp(row.started_at if row else facts.started)
    last = datetime.fromtimestamp(row.last_active_at) if row and row.last_active_at else created
    tokens = (row.input_tokens + row.output_tokens + row.cache_read_tokens + row.cache_write_tokens) if row else 0
    title = (row.title or "").strip() if row else ""
    lines = ["Hermes TUI Status", "", f"Session ID: {host.session_id or ''}", f"Path: {_shown(call)}",
             *([f"Title: {title}"] if title else []),
             f"Model: {facts.model or '(unknown)'} ({facts.provider or 'unknown'})",
             f"Created: {created.strftime(_STAMP)}", f"Last Activity: {last.strftime(_STAMP)}",
             f"Tokens: {tokens:,}", f"Agent Running: {'Yes' if host.busy else 'No'}"]
    return Reply.say(*lines)


def _shown(call: Call[Host]) -> str:
    home, user = call.host.home.path, call.host.environ.get("HOME")
    return "~/" + home.relative_to(user).as_posix() if user and home.is_relative_to(user) else str(home)


def _reasoning(call: Call[Host]) -> str | None:
    """The configured effort (`off` when reasoning is switched off), with whether thinking shows."""
    agent = call.host.config.get("agent")
    raw = agent.get("reasoning_effort") if isinstance(agent, Mapping) else None
    if raw is None or raw == "":
        return None
    t = call.host.strings
    word = str(raw).strip().lower()
    label = t("cli.shared.label_off") if raw is False or word in ("none", "false", "off", "disabled") else word
    shown = call.host.setting("show_reasoning")
    if shown is not None:
        state = t("cli.shared.label_on") if shown else t("cli.shared.label_off")
        label += t("cli.session.reasoning_display_suffix", state=state)
    return label


def _approvals(config: Mapping[str, Any]) -> str:
    approvals = config.get("approvals")
    mode = str(approvals.get("mode", "manual") if isinstance(approvals, Mapping) else "manual").strip().lower()
    return mode if mode in _APPROVAL_MODES else "manual"


def _context(call: Call, facts: Facts) -> str | None:
    if not facts.context_length:
        return None
    t, used = call.host.strings, facts.context_tokens or 0
    percent = max(0, min(100, round(min(used, facts.context_length) / facts.context_length * 100)))
    left = t("cli.session.ctx_left_prefix", percent=max(0, 100 - percent))
    return t("cli.session.ctx_tokens_used", left=left, used=f"{used:,}", max=f"{facts.context_length:,}")


# --- /config ---------------------------------------------------------------------------------------

def config(call: Call[Reports]) -> Reply:
    """The route, the terminal backend, the agent's limits and the config file, boxed as main does."""
    t, environ, facts = call.host.strings, call.host.environ, call.host.facts()
    unset = t("cli.config.value_not_set")
    backend = environ.get("TERMINAL_ENV", "local")
    terminal = call.host.config.get("terminal")
    timeout = environ.get("TERMINAL_TIMEOUT") or (terminal.get("timeout") if isinstance(terminal, Mapping) else None)
    path = call.host.home.path / "config.yaml"
    sections = (
        ("cli.config.section_model", (("cli.config.label_model", facts.model),
                                      ("cli.config.label_base_url", facts.base_url),
                                      ("cli.config.label_api_key", _masked(facts.api_key, t)))),
        ("cli.config.section_terminal", (
            ("cli.config.label_environment", backend),
            *((("cli.config.label_ssh_target", f"{environ.get('TERMINAL_SSH_USER', unset)}@"
                f"{environ.get('TERMINAL_SSH_HOST', unset)}:{environ.get('TERMINAL_SSH_PORT', '22')}"),)
              if backend == "ssh" else ()),
            ("cli.config.label_working_dir", environ.get("TERMINAL_CWD") or str(call.host.cwd)),
            ("cli.config.label_timeout", f"{timeout}s"))),
        ("cli.config.section_agent", (
            ("cli.config.label_max_turns", "unlimited" if not facts.max_turns else str(facts.max_turns)),
            ("cli.config.label_toolsets", ", ".join(facts.toolsets) if facts.toolsets else "all"),
            ("cli.config.label_verbose", str(facts.verbose)))),
        ("cli.config.section_session", (
            ("cli.config.label_started", datetime.fromtimestamp(facts.started).strftime("%Y-%m-%d %H:%M:%S")),
            ("cli.config.label_config_file",
             f"{path} {t('cli.config.loaded') if path.is_file() else t('cli.config.not_found')}"))),
    )
    title, width = t("cli.config.title"), 50
    pad = width - len(title)
    lines = ["", "+" + "-" * width + "+", "|" + " " * (pad // 2) + title + " " * (pad - pad // 2) + "|",
             "+" + "-" * width + "+"]
    for section, rows in sections:
        widest = max(len(t(label)) for label, _ in rows)
        lines += ["", f"  -- {t(section)} --", *(f"  {t(label):<{widest}} {value}" for label, value in rows)]
    return Reply.say(*lines, "")


def _masked(key: str, t: Any) -> str:
    return f"{key[:8]}...{key[-4:]}" if len(key) > 12 else t("cli.config.api_key_not_set")


# --- /usage ----------------------------------------------------------------------------------------

def usage(call: Call[Reports]) -> Reply:
    """The conversation's tokens and calls, its duration, and the context the last request used.
    `/usage reset` redeems a Codex reset credit: not in this build."""
    t, words = call.host.strings, call.args.split()
    if words and words[0].lower() == "reset":
        return not_built("usage reset")
    if words:
        return Reply.say(f"  {t('cli.usage.unknown_subcommand', args=' '.join(words))}")
    row, facts = _row(call), call.host.facts()
    if row is None or not row.api_calls:
        return Reply.say(t("cli.usage.no_api_calls"))

    prompt = row.input_tokens + row.cache_read_tokens + row.cache_write_tokens
    lines = [f"  {t('cli.usage.header_session')}", f"  {'─' * 40}"]
    rows = [("cli.usage.label_model", facts.model), ("cli.usage.label_input_tokens", f"{row.input_tokens:>10,}"),
            ("cli.usage.label_output_tokens", f"{row.output_tokens:>10,}")]
    if row.reasoning_tokens:
        rows.append(("cli.usage.label_reasoning_subset", f"{row.reasoning_tokens:>10,}"))
    rows += [("cli.usage.label_prompt_tokens_total", f"{prompt:>10,}"),
             ("cli.usage.label_completion_tokens", f"{row.output_tokens:>10,}"),
             ("cli.usage.label_total_tokens", f"{prompt + row.output_tokens:>10,}"),
             ("cli.usage.label_api_calls", f"{row.api_calls:>10,}"),
             ("cli.usage.label_session_duration", f"{compact_duration(time.time() - facts.started):>10}")]
    lines += [f"  {t(key):<26} {value}" for key, value in rows]
    used, window = facts.prompt_tokens, facts.context_length
    percent = min(100.0, used / window * 100) if window else 0.0
    mark = "~" if facts.estimated else ""
    lines += [f"  {'─' * 40}",
              f"  {t('cli.usage.label_current_context'):<17} {mark}{used:,} / {window:,} ({mark}{percent:.0f}%)",
              f"  {t('cli.usage.label_messages'):<17} {facts.messages}",
              f"  {t('cli.usage.label_compressions'):<17} {facts.compressions}"]
    return Reply.say(*lines)


def usage_app(call: Call[Reports]) -> Reply:
    """`/usage` in the terminal UI and the desktop: `main`'s `_format_live_usage_tokens` (`tui_gateway`),
    flush-left, the context row from the last request's prompt, no duration row."""
    row, facts = _row(call), call.host.facts()
    if row is None or not row.api_calls:
        return Reply.say(_NO_AGENT_USAGE)
    prompt = row.input_tokens + row.cache_read_tokens + row.cache_write_tokens
    rows = [("Input tokens:", row.input_tokens), ("Output tokens:", row.output_tokens)]
    if row.reasoning_tokens:
        rows.append(("Reasoning tokens:", row.reasoning_tokens))
    rows += [("Prompt tokens:", prompt), ("Completion tokens:", row.output_tokens),
             ("Total tokens:", prompt + row.output_tokens), ("API calls:", row.api_calls)]
    cells = [(label, f"{value:,}") for label, value in rows]
    used, window = min(facts.prompt_tokens, facts.context_length), facts.context_length
    if used and window:
        mark = "~" if facts.estimated else ""
        cells.append(("Current context:", f"{mark}{used:,} / {window:,} ({mark}{round(used / window * 100)}%)"))
    cells += [("Messages:", f"{facts.messages:,}"), ("Compressions:", f"{facts.compressions:,}")]
    lines = ["Session Token Usage", "─" * 40, f"Model: {facts.model or '(unknown)'}",
             *(f"{label:<30}{value}" for label, value in cells)]
    return Reply.say(*lines)


_NO_AGENT_USAGE = "(._.) No active agent -- send a message first."


def compact_duration(seconds: float) -> str:
    """`42s`, `3m`, `2h 5m`, `1.5d`."""
    if seconds < 60:
        return f"{seconds:.0f}s"
    minutes = seconds / 60
    if minutes < 60:
        return f"{minutes:.0f}m"
    hours = minutes / 60
    if hours < 24:
        rest = int(minutes % 60)
        return f"{int(hours)}h {rest}m" if rest else f"{int(hours)}h"
    return f"{hours / 24:.1f}d"


def preview_selection(host: Host, platform: str, enabled: tuple[str, ...] | None = None) -> Selection:
    """Show the defaults a new chat would get, without creating a session or opening a provider."""
    table = plugin_table(host.home, host.environ)
    return selection(table, host.config, platform, ToolFacts.read(host.home.path, host.environ),
                     enabled=enabled, disabled=(), oneshot=False)


class ToolsetHost(Host, Protocol):
    def selected_toolsets(self) -> Selection: ...


class PlatformHost(Host, Protocol):
    def platform_homes(self) -> dict[str, str | None]: ...


def platforms(call: Call[PlatformHost]) -> Reply:
    """Show the owning profile's configuration. Reconnect controls belong to messaging chats."""
    from hermes.core.config.store import Unreadable

    t = call.host.strings
    action = call.args.split(maxsplit=1)[0].lower() if call.args else ""
    if action in {"pause", "resume"}:
        return Reply.say("  " + t("commands.platforms_messaging_only", action=action))
    try:
        homes = call.host.platform_homes()
    except (Unreadable, OSError):
        return Reply.say(t("cli.gateway_status.load_error", error="Could not read this profile's settings."))
    border = "+" + "-" * 60 + "+"
    title = t("cli.gateway_status.header")
    lines = ["", border, "|" + title.center(60) + "|", border, "",
             "  " + t("cli.gateway_status.platform_config_header"), "  " + "-" * 55]
    for label, variable in (("Telegram", "TELEGRAM_BOT_TOKEN"), ("Discord", "DISCORD_BOT_TOKEN"),
                            ("Slack", "SLACK_BOT_TOKEN"), ("WhatsApp", "WHATSAPP_ENABLED")):
        key = label.lower()
        if key in homes:
            destination = f" → {homes[key]}" if homes[key] else ""
            lines.append(f"    ✓ {label:<12} " + t("cli.gateway_status.enabled") + destination)
        else:
            lines.append(f"    ○ {label:<12} " + t("cli.gateway_status.not_configured", env_var=variable))
    return Reply.say(*lines, "", "  " + t("cli.gateway_status.conversations_persist"), "",
                     "  " + t("cli.gateway_status.to_start"), "    hermes gateway run", "",
                     "  " + t("cli.gateway_status.config_file", path=f"{_shown(call)}/config.yaml"), "")


def toolsets(call: Call[ToolsetHost]) -> Reply:
    """Count each grant once before availability, and mark names from this conversation's selection."""
    active = call.host.selected_toolsets()
    table, enabled = active.table, active.enabled or frozenset()
    t = call.host.strings
    border = "+" + "-" * 58 + "+"
    lines = [border, "|" + t("cli.toolsets.header").center(58) + "|", border, ""]
    for name in table.names():
        marker = "(*)" if name in enabled else "   "
        lines.append(f"  {marker} {name:<18} [{len(table.resolve(name)):>2} tools] - {table.description(name)}")
    return Reply.say(*lines, "", "  " + t("cli.toolsets.currently_enabled_legend"), "",
                     "  " + t("cli.toolsets.tip_enable_all"), "  " + t("cli.toolsets.example"))


# --- /tools -----------------------------------------------------------------------------------------

class Catalogs(Host, Protocol):
    def tool_catalog(self) -> ToolSurface:
        """The conversation's tool surface (built for this profile's configured toolsets before a
        conversation is open)."""
        ...


_TOOLS_WIDTH = 78


def tools(call: Call[Catalogs]) -> Reply:
    """Bare: every tool the conversation can reach by toolset, deferred ones included (main's `show_tools`
    lists the catalog before the tool_search bridge: users check an MCP install here). `list`: each toolset
    on or off for the terminal (`hermes tools list`). `enable`/`disable` without names: how to use them;
    with names: not in this build (main saves them and resets the session)."""
    words = call.args.split()
    sub = words[0] if words else ""
    if sub == "list":
        return _tools_list(call)
    if sub in ("enable", "disable"):
        if len(words) > 1:
            return not_built(f"tools {sub}")
        return Reply.say(f"usage: /tools {sub} <name> [name ...]", f"built-in toolset: /tools {sub} web",
                         f"MCP tool: /tools {sub} github:create_issue")
    surface = call.host.tool_catalog()
    definitions = surface.reachable or surface.tools
    t = call.host.strings
    if not definitions:
        return Reply.say(t("cli.tools.none_available"))
    grouped: dict[str, list[tuple[str, str]]] = {}
    for definition in sorted(definitions, key=lambda item: item["function"]["name"]):
        function = definition["function"]
        name, description = str(function["name"]), str(function.get("description") or "").split("\n")[0]
        if ". " in description:   # the first sentence; "e.g." and "v2.0" stay whole
            description = description[:description.index(". ") + 1]
        grouped.setdefault(surface.toolset_of(name) or "unknown", []).append((name, description))
    title = t("cli.tools.header")
    pad = _TOOLS_WIDTH - len(title)
    border = "+" + "-" * _TOOLS_WIDTH + "+"
    lines = ["", border, "|" + " " * (pad // 2) + title + " " * (pad - pad // 2) + "|", border, ""]
    for toolset in sorted(grouped):
        lines += [f"  [{toolset}]", *(f"    * {name:<20} - {text}" for name, text in grouped[toolset]), ""]
    return Reply.say(*lines, f"  {t('cli.tools.total', count=str(len(definitions)))}", "")


def _tools_list(call: Call[Host]) -> Reply:
    host = call.host
    text = list_text(plugin_table(host.home, host.environ), host.config, "cli",
                     ToolFacts.read(host.home.path, host.environ))
    return Reply.say(*text.rstrip("\n").splitlines())


# --- /context --------------------------------------------------------------------------------------

class Breakdowns(Host, Protocol):
    """A host whose conversation can price its context window (`Session.context_breakdown`); None
    before a conversation is open."""

    def context_breakdown(self, *, expanded: bool = False) -> ContextBreakdown | None: ...


# category id -> its cell in the grid and its row; declaration order is display order (`main`'s
# `agent/context_breakdown.py` `_CATEGORIES`).
_GLYPHS = {"system_prompt": "■", "tool_definitions": "▣", "rules": "▩", "skills": "▤", "mcp": "▥",
           "subagent_definitions": "▦", "memory": "▧", "conversation": "▨"}
_FREE = "·"
_COLUMNS, _ROWS = 20, 5    # 100 cells: one per percent of the window
_SOURCES = frozenset({"local_estimate", "provider_usage", "provider_usage_plus_estimate"})


def context(call: Call[Breakdowns]) -> Reply:
    """Show window occupancy, local estimates and the files that contributed to this prompt."""
    t = call.host.strings
    expanded = call.args.strip().lower() in ("all", "full", "details")
    found = _priced(call, expanded)
    if isinstance(found, Exception):
        return Reply.say(f"  {t('cli.context.compute_failed', error=str(found))}")
    if found is None:
        return Reply.say(f"  {t('cli.shared.no_active_agent')}")
    body = [*_grid(found), "", *_breakdown(found, t, expanded)]
    if found.files:
        body += ["", *_file_lines(found)]
    return Reply.say("", f"  {t('cli.context.header', model=found.model)}", "", *(f"  {line}" for line in body), "")


def _file_lines(found: ContextBreakdown) -> list[str]:
    """The context files that went into the prompt, each with its status (`main`'s `render_context_file_lines`)."""
    labels = [_label(file.label) for file in found.files]
    width = max(map(len, labels))
    lines = ["Context files"]
    for file, label in zip(found.files, labels, strict=True):
        glyph, reason = _FILE_STATUS[file.status]
        note = f"  ({reason})" if reason else ""
        lines.append(f"{glyph} {label:<{width}} ~{file.tokens:>9,} tokens{note}")
    return lines


def context_app(call: Call[Breakdowns]) -> Reply:
    """`/context` in the terminal UI and the desktop: `main`'s `_format_live_context_output`
    (`tui_gateway`): the conversation's rows by role, then the breakdown without the grid."""
    t = call.host.strings
    expanded = call.args.strip().lower() in ("all", "full", "details")
    rows = [row for row in call.host.messages() if row.get("role") != "system" or row.get("content")]
    if not rows:
        return Reply.say("Conversation is empty (no messages yet).")
    roles = Counter(str(row.get("role") or "unknown") for row in rows)
    lines = [f"Conversation: {len(rows)} messages",
             "  " + ", ".join(f"{role}: {roles.get(role, 0)}" for role in ("user", "assistant", "tool", "system"))]
    found = _priced(call, expanded)
    if isinstance(found, Exception):
        return Reply.say(*lines, t("cli.context.compute_failed", error=str(found)))
    if found is not None and found.model:
        lines.append(f"Model: {found.model}")
    lines.append("Provider: auto")
    return Reply.say(*lines, *(("", *_breakdown(found, t, expanded)) if found is not None else ()))


def _priced(call: Call[Breakdowns], expanded: bool) -> ContextBreakdown | Exception | None:
    """The host's breakdown, or the error that stopped it: `/context` is a report, so a failure is
    said in the chat, never raised into it."""
    try:
        return call.host.context_breakdown(expanded=expanded)
    except Exception as error:
        return error


def _breakdown(found: ContextBreakdown, t: Strings, expanded: bool) -> list[str]:
    """The categories, the window line and its source, then the details or the hint to ask for them."""
    body = _category_lines(found, t)
    if found.context_max > 0:
        mark = "~" if found.estimated else ""
        body += ["", t("gateway.context.window_line", mark=mark, used=f"{found.context_used:,}",
                       max=f"{found.context_max:,}", pct=found.context_percent)]
        source = t(f"gateway.context.source.{found.source}") if found.source in _SOURCES else found.source
        body.append(t("gateway.context.source_line", source=source))
    if expanded:
        body.extend(_details(found, t))
    else:
        body += ["", t("gateway.context.hint_all")]
    return body


_FILE_STATUS = {
    "loaded": ("✓", ""),
    "truncated": ("◐", "truncated — over context_file_max_chars"),
    "shadowed": ("○", "not loaded — higher-priority context type wins"),
    "blocked": ("✗", "not loaded — blocked by the prompt-injection scan"),
    "flagged": ("⚠", "loaded — matched prompt-injection pattern(s); review the file"),
    "empty": ("○", "not loaded — empty file"),
    "unreadable": ("✗", "not loaded — could not be read"),
    "skipped": ("✗", "not loaded — resolves outside the project or to a protected file"),
}


def _label(text: str) -> str:
    return " ".join(sanitize_display_text(text).replace("\t", " ").splitlines())


def _details(found: ContextBreakdown, t: Strings) -> list[str]:
    """Top 15 of each kind. The same bytes as prompt-size, rounded up at four bytes per token."""
    lines: list[str] = []
    limit = 15
    if found.toolsets:
        lines.extend(["", t("gateway.context.toolsets_title")])
        for group in found.toolsets[:limit]:
            lines.append(t("gateway.context.toolset_row", toolset=f"{_label(group.toolset):<24}",
                           count=f"{group.tool_count:>3}", tokens=f"{(group.json_bytes + 3) // 4:>8,}"))
        if len(found.toolsets) > limit:
            lines.append(t("gateway.context.and_more", count=len(found.toolsets) - limit))
    if found.skills:
        lines.extend(["", t("gateway.context.skills_title")])
        for skill in found.skills[:limit]:
            name = _label(skill.name)
            if len(name) > 28:
                name = name[:27] + "…"
            size = skill.skill_md_bytes
            md = f"~{(size + 3) // 4:>8,}" if size is not None else f"{t('gateway.context.not_available'):>8}"
            lines.append(t("gateway.context.skill_row", name=f"{name:<28}",
                           index_tokens=f"{(skill.index_line_bytes + 3) // 4:>6,}", md_tokens=md))
        if len(found.skills) > limit:
            lines.append(t("gateway.context.and_more", count=len(found.skills) - limit))
    return lines


def _grid(found: ContextBreakdown) -> list[str]:
    total = _COLUMNS * _ROWS
    cells: list[str] = []
    if found.context_max > 0:
        for category in found.categories:
            # a category that holds anything is never invisible
            n = round(category.tokens / found.context_max * total) or (1 if category.tokens > 0 else 0)
            cells += [_GLYPHS.get(category.id, "▪")] * n
        cells = cells[:total]
    cells += [_FREE] * (total - len(cells))
    return [" ".join(cells[row * _COLUMNS:(row + 1) * _COLUMNS]) for row in range(_ROWS)]


def _category_lines(found: ContextBreakdown, t: Strings) -> list[str]:
    lines = [t("gateway.context.category_header")]
    if not found.categories:
        return [*lines, t("gateway.context.no_data_yet")]
    denominator = found.context_max or found.estimated_total
    free_label = t("gateway.context.free_space")
    labels = {c.id: t(f"gateway.context.category.{c.id}") for c in found.categories}
    width = max(len(free_label), *(len(label) for label in labels.values()))
    for category in found.categories:
        share = category.tokens / denominator * 100 if denominator else 0.0
        lines.append(t("gateway.context.category_row", glyph=_GLYPHS.get(category.id, "▪"),
                       label=f"{labels[category.id]:<{width}}", tokens=f"{category.tokens:>9,}", pct=f"{share:>5.1f}"))
    if found.context_max > 0:
        free = max(0, found.context_max - found.estimated_total)
        lines.append(t("gateway.context.category_row", glyph=_FREE, label=f"{free_label:<{width}}",
                       tokens=f"{free:>9,}", pct=f"{free / found.context_max * 100:>5.1f}"))
    return lines


# --- a chat's /usage and /context (`main`'s gateway/slash_commands_status.py) ------------------------

class Readings(Reports, Breakdowns, Protocol):
    """A chat's conversation: its facts and its priced window, and whether the server holds it open
    (`main`'s resident agent, whose counters and compressor its gateway reads)."""

    def resident(self) -> bool: ...


_BAR = 24
_SUFFIXES = {"pinned": " (pinned)", "fallback": " (fallback)"}


def usage_chat(call: Call[Readings]) -> Reply:
    """The conversation's tokens and calls while the server holds it open, then the context breakdown by
    category; before that a rough count over what is stored; with nothing stored, that there is no data.
    `/usage reset` redeems a Codex reset credit: refused off the openai-codex provider, not in this build on it.
    Not built: the provider's account lines, the Nous credits block, rate limits and the prompt-cache line."""
    t, raw = call.host.strings, call.args.strip()
    words = raw.lower().split()
    if words and words[0] != "reset":
        return Reply.say(t("gateway.usage.unknown_subcommand", args=raw))
    facts = call.host.facts()
    if words:
        if facts.provider.strip().lower() != "openai-codex":
            return Reply.say(t("gateway.usage.reset_wrong_provider"))
        return not_built("usage reset")
    row = _row(call)
    if call.host.resident() and row is not None and row.api_calls:
        prompt = row.input_tokens + row.cache_read_tokens + row.cache_write_tokens
        lines = [t("gateway.usage.header_session"), t("gateway.usage.label_model", model=facts.model),
                 t("gateway.usage.label_input_tokens", count=f"{row.input_tokens:,}"),
                 t("gateway.usage.label_output_tokens", count=f"{row.output_tokens:,}"),
                 t("gateway.usage.label_total", count=f"{prompt + row.output_tokens:,}"),
                 t("gateway.usage.label_api_calls", count=row.api_calls)]
        if facts.prompt_tokens > 0:
            mark = "~" if facts.estimated else ""
            lines.append(t("gateway.usage.label_context", used=f"{mark}{facts.prompt_tokens:,}",
                           total=f"{facts.context_length:,}", pct=f"{mark}{_percent(facts):.0f}")
                         + _SUFFIXES.get(facts.window_mark, ""))
        if facts.compressions:
            lines.append(t("gateway.usage.label_compressions", count=facts.compressions))
        found = _priced(call, False)
        if found is not None and not isinstance(found, Exception) and (
                categories := [c for c in found.categories if c.tokens > 0]):
            total = found.estimated_total
            lines += ["", t("gateway.usage.breakdown_header")]
            lines += [t("gateway.usage.breakdown_line", label=t(f"gateway.usage.breakdown_cat_{c.id}"),
                        count=f"{c.tokens:,}", pct=f"~{round(c.tokens / total * 100) if total else 0}")
                      for c in categories]
        return Reply.say(*lines)
    stored = _rough(call)
    if stored is not None:
        approx, count = stored
        return Reply.say(t("gateway.usage.header_session_info"), t("gateway.usage.label_messages", count=count),
                         t("gateway.usage.label_estimated_context", count=f"{approx:,}"),
                         t("gateway.usage.detailed_after_first"))
    return Reply.say(t("gateway.usage.no_data"))


def context_chat(call: Call[Readings]) -> Reply:
    """The window gauge (the last request's prompt over the window, a 24-cell bar, the headroom); while the
    server holds the conversation open, the compaction threshold, the compactions and the session's totals,
    then the breakdown by category (`all`: per toolset and skill too) and the context files; before the
    first answer a rough count over what is stored. Not built: the last compaction's savings line."""
    t = call.host.strings
    expanded = call.args.strip().lower() in ("all", "full", "details")
    facts = call.host.facts()
    used, window = facts.prompt_tokens, facts.context_length
    if used > 0 and window > 0:
        mark = "~" if facts.estimated else ""
        percent = _percent(facts)
        filled = round(percent / 100 * _BAR)
        lines = [t("gateway.context.header"), "", t("gateway.context.model", model=facts.model or "?"),
                 t("gateway.context.window", total=f"{window:,}") + _SUFFIXES.get(facts.window_mark, ""),
                 t("gateway.context.in_use", used=f"{mark}{used:,}", total=f"{window:,}", pct=f"{mark}{percent:.0f}"),
                 t("gateway.context.bar", bar="█" * filled + "░" * (_BAR - filled)),
                 t("gateway.context.headroom", headroom=f"{mark}{max(0, window - used):,}"), ""]
        if not call.host.resident():
            return Reply.say(*lines, t("gateway.context.detail_after_first"))
        lines += _compaction_lines(call, facts, mark)
        found = _priced(call, expanded)
        if found is not None and not isinstance(found, Exception) and found.categories:
            lines += ["", *_breakdown(found, t, expanded)]
            if found.files:
                lines += ["", *_file_lines(found)]
        return Reply.say(*lines)
    stored = _rough(call)
    if stored is None:
        return Reply.say(t("gateway.context.no_data"))
    approx, count = stored
    return Reply.say(t("gateway.context.header"), "",
                     t("gateway.context.estimated", count=f"{approx:,}", messages=count),
                     t("gateway.context.detail_after_first"))


def _compaction_lines(call: Call[Readings], facts: Facts, mark: str) -> list[str]:
    t, used = call.host.strings, facts.prompt_tokens
    lines: list[str] = []
    if facts.threshold > 0:
        share = f"{facts.threshold / facts.context_length * 100:.0f}"
        lines.append(t("gateway.context.over_threshold", threshold=f"{facts.threshold:,}", threshold_pct=share)
                     if used >= facts.threshold else
                     t("gateway.context.threshold", threshold=f"{facts.threshold:,}", threshold_pct=share,
                       to_go=f"{mark}{facts.threshold - used:,}"))
    lines.append(t("gateway.context.compressions", count=facts.compressions))
    row = _row(call)
    calls, given, made, thought = ((row.api_calls, row.input_tokens, row.output_tokens, row.reasoning_tokens)
                                   if row is not None else (0, 0, 0, 0))
    billed = given + (row.cache_read_tokens + row.cache_write_tokens if row is not None else 0) + made
    return [*lines, "", t("gateway.context.totals_header", calls=calls),
            t("gateway.context.totals_line", input=f"{given:,}", output=f"{made:,}", reasoning=f"{thought:,}"),
            t("gateway.context.total_billed", total=f"{billed:,}"), t("gateway.context.throughput_note")]


def _percent(facts: Facts) -> float:
    return min(100.0, facts.prompt_tokens / facts.context_length * 100) if facts.context_length else 0.0


def _rough(call: Call[Host]) -> tuple[int, int] | None:
    """(rough tokens, count) over the stored user and assistant messages with content; None without any."""
    rows = [row for row in call.host.messages() if row.get("role") in ("user", "assistant") and row.get("content")]
    return (rough_rows(rows), len(rows)) if rows else None
