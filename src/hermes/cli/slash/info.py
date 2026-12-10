"""`/help`, `/profile`, `/version`: what a user reads about the commands and the install."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.cli.slash.registry import registry
from hermes.cli.slash.reply import Call, Line, Reply, Span, Tone, indent

if TYPE_CHECKING:
    from hermes.cli.i18n import Strings
    from hermes.cli.slash._skills import SkillCommand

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
# Rows /help leaves out while their feature cannot run here: /fast needs a model with a fast tier.
_UNAVAILABLE = frozenset({"/fast"})


def help_(call: Call) -> Reply:
    """Bare: every command by section, skill commands as one count line, bundles, quick commands,
    then hints. `/help skills`: every skill command. `/help <text>`: rows whose name or description
    holds the text, matching skill commands included."""
    from hermes.cli.slash import _skills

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
    hints = ("cli.help.tip_line", "cli.help.multiline_hint", "cli.help.draft_editor_hint", "cli.help.paste_image_hint")
    lines += [(), *(indent(t(key), Tone.DIM) for key in hints), ()]
    return Reply(tuple(lines), word_wrap=True)


def _skill_list(call: Call, commands: Mapping[str, SkillCommand]) -> Reply:
    from hermes.cli.slash import _skills

    t = call.host.strings
    if commands:
        lines: list[Line] = [(), (Span("  ⚡ "), Span(t("cli.help.skill_commands"), Tone.BOLD),
                                  Span(f" ({t('cli.help.n_installed', count=str(len(commands)))}):"))]
        lines += [_row(name, c.description, 22) for name, c in sorted(commands.items())]
    else:
        lines = [(), indent(t("cli.help.no_skill_commands"))]
    lines += [(Span("    "), Span(f"⚠ {note}", Tone.DIM)) for note in _skills.collision_notes(call.host)]
    return Reply((*lines, ()), word_wrap=True)


def _bundle_rows(call: Call) -> list[Line]:
    from hermes.cli.slash import _skills

    t = call.host.strings
    found = _skills.bundles(call.host.home.path)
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
    from hermes.cli.slash.registry import Surface

    by_category: dict[str, list[tuple[str, str]]] = {}
    for command in registry().commands:
        if not command.runs_on(Surface.CLI):
            continue
        text = t.get(f"slash.{command.name}.description") or command.description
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


def profile(call: Call) -> Reply:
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


def version(call: Call) -> Reply:
    """What `hermes --version` prints: label, install, Python, SDK, then the update status."""
    import os

    from hermes.cli.commands.version import report

    # This tree is the install: src/hermes/cli/slash/info.py.
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.realpath(__file__))))))
    return Reply.say(*report(root, call.host.home, call.host.environ))
