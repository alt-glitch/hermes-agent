"""`/help`, `/profile`, `/version`: what a user reads about the commands and the install."""

from __future__ import annotations

from hermes.cli.slash.registry import SlashCommand, registry
from hermes.cli.slash.reply import Call, Line, Reply, Span, Tone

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


def help_(call: Call) -> Reply:
    t = call.host.strings
    query = call.args.strip().lower()
    header = (str(call.host.setting("help_header") or "").strip() or t("cli.help.header"))[:_HEADER_WIDTH]
    lines: list[Line] = [_bold(""), _bold(f"+{'-' * _HEADER_WIDTH}+"), _bold(f"|{header:^{_HEADER_WIDTH}}|"),
                         _bold(f"+{'-' * _HEADER_WIDTH}+")]
    for title, rows in _sections(call):
        shown = [(name, text) for name, text in rows
                 if not query or query in name.lower() or query in text.lower()]
        if not shown:
            continue
        section = t(f"cli.help.section_{_SECTION_KEYS[title]}") if title in _SECTION_KEYS else title
        lines += [(), ((Span("  "), Span(f"── {section} ──", Tone.BOLD)))]
        lines += [_row(name, text) for name, text in shown]
    if query:
        return Reply((*lines, (), ((Span("  "), Span(t("cli.help.filtered_by", query=call.args.strip()), Tone.DIM))),
                      ()))
    from hermes.cli.repl.tips import random_tip

    tip = random_tip(call.host.strings)
    hints = [t("cli.help.tip_line", tip=tip), t("cli.help.multiline_hint"), t("cli.help.draft_editor_hint"),
             t("cli.help.paste_image_hint")]
    lines += [(), *(((Span("  "), Span(hint, Tone.DIM)),) for hint in hints), ()]
    return Reply(tuple(lines))


def _sections(call: Call) -> list[tuple[str, list[tuple[str, str]]]]:
    t = call.host.strings
    by_category: dict[str, list[tuple[str, str]]] = {}
    for command in registry().commands:
        if not command.runs_on(call.host.surface):
            continue
        text = _describe(command, t)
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


def _describe(command: SlashCommand, t: object) -> str:
    translated = t.get(f"slash.{command.name}.description")  # type: ignore[attr-defined]
    return translated if translated is not None else command.description


def _row(name: str, text: str) -> Line:
    return (Span("    "), Span(f"{name:<15}", Tone.ACCENT), Span(" "), Span("-", Tone.DIM), Span(f" {text}"))


def _bold(text: str) -> Line:
    return (Span(text, Tone.BOLD),) if text else ()


def profile(call: Call) -> Reply:
    home = call.host.home
    t = call.host.strings
    name = home.profile.name
    return Reply.say(t("cli.profile.line", profile=name, home=str(home.path)))


def version(call: Call) -> Reply:
    import os

    from hermes.cli import install
    from hermes.cli.commands.version import label

    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.realpath(__file__))))))
    facts, stamp = install.read(root, call.host.home, {})
    settings = install.settings(stamp, os.path.join(call.host.home.root, "config.yaml"), facts.id)
    return Reply.say(label(facts, settings, {}))
