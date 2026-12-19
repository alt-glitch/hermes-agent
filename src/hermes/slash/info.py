"""`/help`, `/profile`, `/version`: what a user reads about the commands and the install."""

import getpass
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.services import install
from hermes.services.version import report as version_report
from hermes.services.version import title as version_title
from hermes.slash.registry import Surface, registry
from hermes.slash.reply import Call, Host, Line, Reply, Span, Tone, indent, number

if TYPE_CHECKING:
    from hermes.core.i18n import Strings
    from hermes.slash.skills import SkillCommand

_HEADER_WIDTH = 55
# The Session category is long, so /help splits it (the names stay identifiers; titles are localized).
_SESSION_SUBGROUPS = {
    "Context": ("compress", "compact", "context", "ctx", "status"),
    "Background & Automation": ("bg", "btw", "agents", "tasks", "queue", "q", "steer", "s", "goal", "refine",
                                "loop", "moa", "journey", "learning", "memory-graph"),
}
_SECTION_KEYS = {"Session": "session", "Configuration": "configuration", "Tools & Skills": "tools_skills",
                 "Info": "info", "Exit": "exit", "Context": "context",
                 "Background & Automation": "background_automation"}
HINTS = ("cli.help.tip_line", "cli.help.multiline_hint", "cli.help.draft_editor_hint", "cli.help.paste_image_hint")
# Rows /help leaves out while their feature cannot run here: /fast needs a model with a fast tier.
_UNAVAILABLE = frozenset({"/fast"})


def help_(call: Call[Host]) -> Reply:
    """Bare: every command by section, skill commands as one count line, bundles, quick commands,
    then hints. `/help skills`: every skill command. `/help <text>`: rows whose name or description
    holds the text, matching skill commands included."""
    from hermes.slash import skills as _skills

    if call.host.surface is Surface.GATEWAY:
        return _gateway_help(call)
    t, arg = call.host.strings, call.args.strip()
    commands = _skills.skill_commands(call.host)
    if arg.lower() in ("skills", "skill"):
        return _skill_list(call, commands)
    query = arg.lower()
    header = (str(call.host.setting("help_header") or "").strip() or t("cli.help.header"))[:_HEADER_WIDTH]
    rule = f"+{'-' * _HEADER_WIDTH}+"
    lines: list[Line] = [(), _bold(rule), _bold(f"|{header:^{_HEADER_WIDTH}}|"), _bold(rule)]
    for title, rows in _sections(t):
        shown = [(name, text) for name, text in rows if name not in _UNAVAILABLE
                 and (not query or query in name.lower() or query in text.lower())]
        if shown:
            section = t(f"cli.help.section_{_SECTION_KEYS[title]}") if title in _SECTION_KEYS else title
            lines += [(), (Span("  "), Span(f"── {section} ──", Tone.BOLD))]
            lines += [_row(name, text) for name, text in shown]
    if query:
        matched = [(name, c.description) for name, c in sorted(commands.items())
                   if query in name.lower() or query in c.description.lower()]
        if matched:
            lines += [(), (Span("  ⚡ "), Span(t("cli.help.skill_commands"), Tone.BOLD),
                           Span(f" ({t('cli.help.matching_query', query=arg)}):"))]
            lines += [_row(name, text, 22) for name, text in matched]
        return Reply((*lines, (), indent(t("cli.help.filtered_by", query=arg), Tone.DIM), ()), word_wrap=True)
    if commands:
        lines += [(), (Span("  ⚡ "), Span(t("cli.help.skill_commands"), Tone.BOLD),
                       Span(f": {t('cli.help.n_installed', count=str(len(commands)))} — "),
                       Span("/help skills", Tone.DIM), Span(f" {t('cli.help.to_list_them')}"))]
    lines += _bundle_rows(call)
    lines += _quick_rows(call.host.config, t)
    if call.host.setting("platform") != "tui":
        # The classic prompt's keys, which `main`'s server printed for its desktop too. `main`'s terminal UI drew its
        # own /help with its own keys and never showed these: its Ctrl+P expands a paste, it has no Alt+V or \+Enter.
        lines += [(), *(indent(t(key), Tone.DIM) for key in HINTS), ()]
    return Reply(tuple(lines), word_wrap=True)


def _skill_list(call: Call, commands: Mapping[str, SkillCommand]) -> Reply:
    from hermes.slash import skills as _skills

    t = call.host.strings
    if commands:
        lines: list[Line] = [(), (Span("  ⚡ "), Span(t("cli.help.skill_commands"), Tone.BOLD),
                                  Span(f" ({t('cli.help.n_installed', count=str(len(commands)))}):"))]
        lines += [_row(name, c.description, 22) for name, c in sorted(commands.items())]
    else:
        lines = [(), indent(t("cli.help.no_skill_commands"))]
    lines += [(Span("    "), Span(f"⚠ {note}", Tone.DIM)) for note in _skills.collision_notes(call.host)]
    return Reply((*lines, ()), word_wrap=True)


def _bundle_rows(call: Call[Host]) -> list[Line]:
    from hermes.slash import skills as _skills

    t = call.host.strings
    found = _skills.bundles(call.host.home.path, call.host.environ)
    if not found:
        return []
    lines: list[Line] = [(), (Span("  ▣ "), Span(t("cli.help.skill_bundles"), Tone.BOLD),
                              Span(f" ({t('cli.help.n_installed', count=str(len(found)))}):"))]
    for name, bundle in sorted(found.items()):
        count = str(len(bundle.skills))
        lines.append((*_row(name, bundle.description, 22), Span(" "),
                      Span(f"({t('cli.help.n_skills', count=count)})", Tone.DIM)))
    return lines


def _quick_rows(config: Mapping[str, Any], t: Strings) -> list[Line]:
    quick = config.get("quick_commands")
    if not isinstance(quick, Mapping) or not quick:
        return []
    lines: list[Line] = [(), (Span("  ⚡ "), Span(t("cli.help.quick_commands"), Tone.BOLD),
                              Span(f" ({t('cli.help.n_configured', count=str(len(quick)))}):"))]
    for name, spec in sorted(quick.items(), key=lambda item: str(item[0])):
        spec = spec if isinstance(spec, Mapping) else {}
        lines.append(_row(f"/{name}", str(spec.get("description", spec.get("type", ""))), 22))
    return lines


def _sections(t: Strings) -> list[tuple[str, list[tuple[str, str]]]]:
    """(title, rows) in registry order, the Session category split into its sub-groups."""
    by_category: dict[str, list[tuple[str, str]]] = {}
    for command in registry().commands:
        if not command.runs_on(Surface.CLI):
            continue
        text = command.describe(t)
        rows = by_category.setdefault(command.category, [])
        rows.append((f"/{command.name}", t("cli.help.usage_suffix", description=text, command=command.name,
                                            args=command.args) if command.args else text))
        rows += [(f"/{alias}", t("cli.help.alias_suffix", description=text, command=command.name))
                 for alias in command.aliases]
    out: list[tuple[str, list[tuple[str, str]]]] = []
    for category, rows in by_category.items():
        if category != "Session":
            out.append((category, rows))
            continue
        home_of = {f"/{name}": sub for sub, names in _SESSION_SUBGROUPS.items() for name in names}
        buckets: dict[str, list[tuple[str, str]]] = {"Session": [], **{sub: [] for sub in _SESSION_SUBGROUPS}}
        for name, text in rows:
            buckets[home_of.get(name, "Session")].append((name, text))
        out += list(buckets.items())
    return out


def _row(name: str, text: str, width: int = 15) -> Line:
    return (Span("    "), Span(f"{name:<{width}}", Tone.ACCENT), Span(" "), Span("-", Tone.DIM), Span(f" {text}"))


def _bold(text: str) -> Line:
    return (Span(text, Tone.BOLD),)


def profile(call: Call[Host]) -> Reply:
    """The profile's name (`display name (id)` when profile.yaml names it) and its home, under `~/`
    when it lies in the user's home. The gateway answers the same two lines."""
    home, t = call.host.home, call.host.strings
    shown, user = str(home.path), call.host.environ.get("HOME")
    if user and home.path.is_relative_to(user):
        shown = "~/" + home.path.relative_to(user).as_posix()
    name = home.profile.name
    display = _display_name(home.path / "profile.yaml")
    label = f"{display} ({name})" if display and display != name else name
    return Reply.say("", f"  {t('cli.commands.profile.profile', profile=label)}",
                     f"  {t('cli.commands.profile.home', home=shown)}", "")


def _display_name(path: Path) -> str:
    from hermes.core.config import yaml

    try:
        meta = yaml.parse(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YamlError):
        return ""
    return str(meta.get("display_name") or "").strip() if isinstance(meta, Mapping) else ""


# --- messaging ------------------------------------------------------------------------------------

_SKILL_PREVIEW = 10
_PAGE = 20


def _gateway_help(call: Call[Host]) -> Reply:
    """A chat's `/help`: every command messaging runs, one line each with its aliases, then the first
    ten skill commands. `/help <page>`: commands and every skill command, `page_size` lines a page
    (the surface's setting: Telegram's messages are shorter). Markdown, as main sends it."""
    from hermes.slash import skills as _skills

    t, arg = call.host.strings, call.args.strip()
    skills = _skills.skill_commands(call.host)
    if (page := number(arg)) is not None:
        return _gateway_pages(call, page, skills)
    lines = [t("gateway.help.header"), *_gateway_lines(call)]
    if skills:
        names = sorted(skills)
        lines.append(t("gateway.help.skill_header", count=len(names)))
        lines += [f"`{name}` — {skills[name].description}" for name in names[:_SKILL_PREVIEW]]
        if len(names) > _SKILL_PREVIEW:
            lines.append(t("gateway.help.more_use_commands", count=len(names) - _SKILL_PREVIEW))
    return Reply.say(*"\n".join(lines).split("\n"))


def _gateway_lines(call: Call[Host]) -> list[str]:
    """`/name args -- description (alias: /a)` for each command messaging runs: its own, the shared
    ones, and a terminal command whose `gateway_gate` config key is on."""
    t, lines = call.host.strings, []
    for command in registry().gateway(call.host.config):
        described = command.describe(t)
        aliases = ", ".join(f"`/{alias}`" for alias in command.aliases)
        note = t("slash.shared.alias_note", aliases=aliases) if aliases else ""
        lines.append(f"`/{command.name}{' ' + command.args if command.args else ''}` -- {described}{note}")
    return lines


def _gateway_pages(call: Call, requested: int, skills: Mapping[str, SkillCommand]) -> Reply:
    t = call.host.strings
    entries = _gateway_lines(call)
    if skills:
        entries += ["", t("gateway.commands.skill_header")]
        entries += [f"`{name}` — {skills[name].description.strip() or t('gateway.commands.default_desc')}"
                    for name in sorted(skills)]
    size = call.host.setting("page_size")
    size = size if isinstance(size, int) and size > 0 else _PAGE
    pages = max(1, -(-len(entries) // size))
    page = max(1, min(requested, pages))
    lines = [t("gateway.commands.header", total=len(entries), page=page, total_pages=pages), "",
             *entries[(page - 1) * size:page * size]]
    if pages > 1:
        nav = ([t("gateway.commands.nav_prev", page=page - 1, command="help")] if page > 1 else []) + (
            [t("gateway.commands.nav_next", page=page + 1, command="help")] if page < pages else [])
        lines += ["", " | ".join(nav)]
    if page != requested:
        lines.append(t("gateway.commands.out_of_range", requested=requested, page=page))
    return Reply.say(*lines)


def version(call: Call[Host]) -> Reply:
    """A terminal's `/version`: what `hermes --version` prints (label, install, Python, SDK, then the
    update status), as `main`'s REPL and its terminal UI's slash worker print it."""
    return Reply.say(*version_report(install.executing_root(), call.host.home, call.host.environ))


def version_chat(call: Call[Host]) -> Reply:
    """A chat's `/version`: the label line alone (`main`'s gateway answers `format_banner_version_label`)."""
    return Reply.say(version_title(call.host.home, call.host.environ))


def whoami(call: Call[Host]) -> Reply:
    """`/whoami` in a terminal: the local surface has no access tiers (`main`'s CLI `_handle_whoami`)."""
    t = call.host.strings
    try:
        user = getpass.getuser() or "?"
    except (OSError, KeyError):
        user = "?"
    rows = (("cli.whoami.you_label", t("cli.whoami.you_value")), ("cli.whoami.user_label", user),
            ("cli.whoami.tier_label", t("cli.whoami.tier_value")),
            ("cli.whoami.slash_commands_label", t("cli.whoami.slash_commands_value")))
    return Reply.say("", *(f"  {t(label):<15} {value}" for label, value in rows), "")
