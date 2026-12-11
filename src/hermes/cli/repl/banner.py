"""The startup banner: main's look, laid out as text the way `rich` lays it out, without `rich`.

Main clears the screen, prints the logo (from 95 columns), then a bordered panel titled with the
version label: the caduceus, the model, the working directory and the session on the left; the
tools by toolset, the skills by category and the counts on the right. Under 80 columns, or with
`display.compact`, a two-line box stands in for it. Both `display.cli_layout` values show the same
banner. `gather` collects the facts without opening the session; `render` is a pure function of
them, the width, the skin and whether color is on. Colors are downsampled to what the terminal
shows (`TERM`, `COLORTERM`), as main's console does.
"""

from __future__ import annotations

import itertools
import os
import re
import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from hermes.cli.repl.skins import Skin
    from hermes.core.config.store import Config
    from hermes.core.home import Home
    from hermes.tools import ToolSurface

Group = tuple[str, tuple[str, ...]]

CLEAR = "\x1b[2J\x1b[H"
TAGLINE = "{name} - AI Agent Framework"  # cli.render.banner_tagline in English
_RELEASES = "https://github.com/NousResearch/hermes-agent/releases/tag"


@dataclass(frozen=True, slots=True)
class Facts:
    """What the banner shows, gathered without opening the session (the prompt comes first)."""

    model: str
    cwd: Path
    session_id: str
    title: str = "Hermes Agent"                 # `hermes --version`'s first line
    release_url: str = ""                       # the title's link, when the checkout sits on a release
    toolsets: tuple[Group, ...] = ()            # toolset -> its tools, both sorted, unavailable ones too
    waiting: frozenset[str] = frozenset()       # tools of an enabled toolset that is not available yet
    tool_count: int = 0                         # the tools[] the model is sent
    skills: tuple[Group, ...] | None = ()       # category -> skills; None when the skills toolset is off
    profile: str = ""                           # a non-default profile's name
    yolo: bool = False
    compact: bool = False                       # display.compact
    palette: str = "truecolor"                  # "truecolor", "256" or "16"
    tagline: str = TAGLINE


def gather(home: Home, config: Mapping[str, Any], *, model: str, cwd: Path, session_id: str,
           surface: ToolSurface | None = None) -> Facts:
    """*surface* is a resumed conversation's pinned tools[] (else the CLI's tools are built)."""
    environ = os.environ
    section = config.get("model")
    provider = str(section.get("provider") or "") if isinstance(section, Mapping) else ""
    display = config.get("display")
    title, url = _quiet(lambda: _version(home, environ), ("Hermes Agent", ""))
    toolsets, waiting, count, skills_on = _quiet(lambda: _tools(config, environ, model, provider, surface),
                                                 ((), frozenset(), 0, True))
    skills = _quiet(lambda: _skills(home, config, environ, kanban=surface is None), ()) if skills_on else None
    return Facts(model=model, cwd=cwd, session_id=session_id, title=title, release_url=url, toolsets=toolsets,
                 waiting=waiting, tool_count=count, skills=skills,
                 profile="" if home.profile.is_default else home.profile.name,
                 yolo=bool(environ.get("HERMES_YOLO_MODE")),
                 compact=bool(display.get("compact")) if isinstance(display, Mapping) else False,
                 palette=_palette(environ))


def render(facts: Facts, *, width: int, color: bool, skin: Skin, classic: bool) -> str:
    """The banner's text without its final newline; *classic* changes nothing (main shows one banner)."""
    if facts.compact or width < 80:
        lines = _compact(facts, width, skin)
    else:
        lines = [[]]
        if width >= 95:
            for art in _markup(skin.banner_logo or _art("logo.txt")):
                lines += _wrap(art, width, fold=True)
            lines.append([])
        lines += _panel(facts, width, skin)
    text = "\n".join(_paint(line, color, facts.palette) for line in lines)
    return CLEAR + text if color else text


# -- gathering ------------------------------------------------------------------------------------


def _quiet[T](fn: Callable[[], T], default: T) -> T:
    """A banner fact that cannot be read shows its empty value; the session still starts."""
    try:
        return fn()
    except Exception:
        return default


def _version(home: Home, environ: Mapping[str, str]) -> tuple[str, str]:
    """The label `hermes --version` prints (files only while the install stamp holds) and a link to
    the release the checkout's tags name."""
    from hermes.cli import install
    from hermes.cli.commands.version import label

    root = str(Path(os.path.realpath(__file__)).parents[4])  # src/hermes/cli/repl/banner.py
    facts, stamp = install.read(root, home, environ)
    title = label(facts, install.settings(stamp, os.path.join(home.root, "config.yaml"), facts.id), environ)
    stamp.save()
    version = facts.checkout.version if facts.checkout else ""
    url = f"{_RELEASES}/v{version.split('+')[0]}" if version[:1].isdigit() else ""
    return title, url


def _config(config: Mapping[str, Any]) -> Config:
    from hermes.core.config.store import Config

    return Config(dict(config))


def _tools(config: Mapping[str, Any], environ: Mapping[str, str], model: str,
           provider: str, pinned: ToolSurface | None = None) -> tuple[tuple[Group, ...], frozenset[str], int, bool]:
    """The CLI's tools[] grouped by toolset, plus every enabled toolset none of whose tools is
    available yet (main shows those in yellow); and whether the skills toolset is on."""
    from hermes.tools import SurfaceContext, build_surface, registry

    ctx = SurfaceContext(platform="cli", model=model, provider=provider, oneshot=False, config=_config(config),
                         environ=environ)
    surface = pinned or build_surface(ctx)
    groups: dict[str, set[str]] = {}
    for name in surface.names:   # a resumed conversation is shown as main's session snapshot groups it
        spec = surface.lookup(name)
        toolset = surface.toolset_of(name) if pinned else spec.toolset if spec else None
        groups.setdefault(_toolset_label(toolset), set()).add(name)
    enabled: set[str] = set()
    for name in registry.platform_toolsets(ctx):
        if name in ("all", "*"):
            enabled |= set(registry.TOOLSETS)
        elif name.startswith("hermes-"):
            enabled |= set(registry.PLATFORM_TOOLSETS.get(name.removeprefix("hermes-"), ()))
        else:
            enabled.add(name)
    enabled -= set(registry.disabled_toolsets(ctx))
    members: dict[str, list[str]] = {}
    for name, toolset in surface.toolsets.items():
        members.setdefault(toolset, []).append(name)
    waiting: set[str] = set()
    for toolset, names in members.items():
        if toolset in enabled and not any(surface.lookup(name) for name in names):
            groups.setdefault(_toolset_label(toolset), set()).update(names)
            waiting.update(names)
    listed = tuple((toolset, tuple(sorted(names))) for toolset, names in sorted(groups.items()))
    return listed, frozenset(waiting), len(surface.tools), not enabled or "skills" in enabled


def _toolset_label(toolset: str | None) -> str:
    return toolset.removesuffix("_tools") if toolset else "other"


def _skills(home: Home, config: Mapping[str, Any], environ: Mapping[str, str], *,
            kanban: bool) -> tuple[Group, ...]:
    """The skills a CLI session is offered, by category. Main's CLI scans a new chat with a kanban
    board pinned (*kanban*), so skills for the kanban environment are listed too; a resumed one
    shows its session snapshot's skills, which leave them out."""
    from hermes.tools.skills import SkillSettings, load_catalog

    settings = SkillSettings.parse(home, _config(config), environ)
    if kanban:
        settings = replace(settings, environments=settings.environments | {"kanban"})
    disabled = settings.disabled_for("cli")
    grouped: dict[str, list[str]] = {}
    for entry in load_catalog(settings).loadable():
        if entry.offerable(settings) and not entry.is_disabled(disabled):
            grouped.setdefault(entry.list_category or "general", []).append(entry.name)
    return tuple((category, tuple(sorted(names))) for category, names in sorted(grouped.items()))


def _palette(environ: Mapping[str, str]) -> str:
    """The colors the terminal shows, read as main's console reads them."""
    if os.name == "nt" or environ.get("COLORTERM", "").strip().lower() in ("truecolor", "24bit"):
        return "truecolor"
    depth = environ.get("TERM", "").strip().lower().rpartition("-")[2]
    return "256" if depth in ("256color", "kitty") else "16"


def _art(name: str) -> str:
    return (Path(__file__).with_name("art") / name).read_text(encoding="utf-8").rstrip("\n")


# -- styled text ----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Style:
    fg: str = ""        # "#rrggbb" or a standard color name
    bold: bool = False
    dim: bool = False
    link: str = ""


PLAIN = Style()
Span = tuple[str, Style]
Line = list[Span]
_TAG = re.compile(r"\[([a-z#/@][^\[\]]*?)\]")
_WORD = re.compile(r"\s*\S+\s*")
_NAMES = ("black", "red", "green", "yellow", "blue", "magenta", "cyan", "white")


def _markup(text: str) -> list[Line]:
    """Skin art written in rich's markup (`[bold #FFD700]...[/]`), as styled lines."""
    lines: list[Line] = [[]]
    stack = [PLAIN]

    def emit(chunk: str) -> None:
        first, *rest = chunk.split("\n")
        if first:
            lines[-1].append((first, stack[-1]))
        for part in rest:
            lines.append([(part, stack[-1])] if part else [])

    pos = 0
    for match in _TAG.finditer(text):
        emit(text[pos:match.start()])
        tag, pos = match.group(1), match.end()
        if tag.startswith("/"):
            if len(stack) > 1:
                stack.pop()
            continue
        style, words = stack[-1], iter(tag.split())
        for word in words:
            if word == "on":
                next(words, None)  # a background: not drawn by the banner
            elif word in ("bold", "dim"):
                style = replace(style, **{word: True})
            elif word.startswith("#") or word in _NAMES:
                style = replace(style, fg=word)
        stack.append(style)
    emit(text[pos:])
    return lines


def _cells(text: str) -> int:
    if text.isascii():
        return len(text)
    return sum(0 if unicodedata.combining(c) else 2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in text)


def _plain(line: Line) -> str:
    return "".join(text for text, _ in line)


def _slice(line: Line, start: int, end: int) -> Line:
    """Characters *start*..*end* of *line*, styles kept."""
    out, pos = [], 0
    for text, style in line:
        lo, hi = max(start - pos, 0), min(end - pos, len(text))
        if lo < hi:
            out.append((text[lo:hi], style))
        pos += len(text)
    return out


def _crop(line: Line, width: int) -> Line:
    """*line* cut to at most *width* cells."""
    out, used = [], 0
    for text, style in line:
        keep = ""
        for c in text:
            if used + _cells(c) > width:
                break
            keep += c
            used += _cells(c)
        if keep:
            out.append((keep, style))
        if len(keep) < len(text):
            break
    return out


def _breaks(plain: str, width: int, fold: bool) -> list[int]:
    """Where a line breaks between words to fit *width*; a word wider than a line is folded into
    pieces, or left whole to be cut short."""
    offsets, used = [], 0
    for match in _WORD.finditer(plain):
        start, word = match.start(), match.group()
        need = _cells(word.rstrip())
        if width - used >= need:
            used += _cells(word)
        elif need > width and fold:
            chunks = [_plain(c) for c in _chop(word, width)]
            for chunk in chunks:
                if start:
                    offsets.append(start)
                start += len(chunk)
            used = _cells(chunks[-1])
        else:
            if start:
                offsets.append(start)
            used = _cells(word)
    return offsets


def _chop(text: str, width: int) -> list[Line]:
    chunks: list[Line] = []
    rest: Line = [(text, PLAIN)]
    while _plain(rest):
        head = _crop(rest, width) or _slice(rest, 0, 1)
        chunks.append(head)
        rest = _slice(rest, len(_plain(head)), len(text))
    return chunks


def _wrap(line: Line, width: int, *, fold: bool = False) -> list[Line]:
    """*line* broken between words into lines of at most *width* cells; whitespace a break leaves at
    a line's end stays while it fits, and a word still too wide ends in `…` unless *fold*."""
    plain = _plain(line)
    pieces = []
    for start, end in itertools.pairwise([0, *_breaks(plain, width, fold), len(plain)]):
        piece = _slice(line, start, end)
        text = _plain(piece)
        excess = len(text) - width
        if excess > 0:
            piece = _slice(piece, 0, len(text) - min(len(text) - len(text.rstrip()), excess))
        if not fold and _cells(_plain(piece)) > width:
            kept = _crop(piece, width - 1)
            cut = _slice(piece, len(_plain(kept)), len(_plain(kept)) + 1)
            piece = [*kept, ("…", cut[0][1] if cut else PLAIN)]
        pieces.append(piece)
    return pieces


def _pad(line: Line, width: int) -> Line:
    gap = width - _cells(_plain(line))
    return [*line, (" " * gap, PLAIN)] if gap > 0 else line


# -- layout ---------------------------------------------------------------------------------------


def _reduce(excess: int, ratios: list[int], caps: list[int], values: list[int]) -> list[int]:
    """Take *excess* off *values* in proportion to *ratios*, at most *caps* each."""
    ratios = [r if cap else 0 for r, cap in zip(ratios, caps, strict=True)]
    total, out = sum(ratios), []
    for ratio, cap, value in zip(ratios, caps, values, strict=True):
        if ratio and total > 0:
            taken = min(cap, round(ratio * excess / total))
            out.append(value - taken)
            excess -= taken
            total -= ratio
        else:
            out.append(value)
    return out


def _collapse(widths: list[int], room: int) -> list[int]:
    """The widest column gives way to the next widest until the row fits; then all evenly."""
    excess = sum(widths) - room
    while excess > 0:
        top = max(widths)
        difference = top - max((w for w in widths if w != top), default=0)
        if not difference:
            break
        widths = _reduce(excess, [int(w == top) for w in widths], [min(excess, difference)] * len(widths), widths)
        excess = sum(widths) - room
    return _reduce(excess, [1] * len(widths), widths, widths) if excess > 0 else widths


def _grid(left: list[Line], right: list[Line], room: int) -> list[Line]:
    """Two top-aligned columns two cells apart, no wider than *room*; cells wrap at words."""
    gap = 2
    widths = [min(max(_cells(_plain(line)) for line in column) + pad, room)
              for column, pad in ((left, gap), (right, 0))]
    if sum(widths) > room:
        widths = _collapse(widths, room)
    columns = [[piece for line in column for piece in _wrap(line, max(width - pad, 1))]
               for column, width, pad in ((left, widths[0], gap), (right, widths[1], 0))]
    height = max(len(column) for column in columns)
    return [[*_pad(columns[0][i] if i < len(columns[0]) else [], widths[0]),
             *_pad(columns[1][i] if i < len(columns[1]) else [], widths[1])] for i in range(height)]


@dataclass(frozen=True, slots=True)
class _Look:
    accent: Style
    heading: Style
    dim: Style
    text: Style
    title: Style
    border: Style
    session: Style

    @classmethod
    def of(cls, skin: Skin) -> _Look:
        accent = skin.color("banner_accent", "#FFBF00")
        return cls(Style(fg=accent), Style(fg=accent, bold=True),
                   Style(fg=skin.color("banner_dim", "#B8860B"), dim=True),
                   Style(fg=skin.color("banner_text", "#FFF8DC")),
                   Style(fg=skin.color("banner_title", "#FFD700"), bold=True),
                   Style(fg=skin.color("banner_border", "#CD7F32")),
                   Style(fg=skin.color("session_border", "#8B8682"), dim=True))


def _panel(facts: Facts, width: int, skin: Skin) -> list[Line]:
    look = _Look.of(skin)
    room = width - 6
    rows = _grid(_left(facts, skin, look), _right(facts, width, look), room)
    edge = ("│", look.border)
    body = [[edge, ("  ", PLAIN), *_pad(row, room), ("  ", PLAIN), edge] for row in rows]
    return [_top(facts, width, look), *body, [("╰" + "─" * (width - 2) + "╯", look.border)]]


def _top(facts: Facts, width: int, look: _Look) -> Line:
    inner = width - 4
    title = replace(look.title, link=facts.release_url)
    label = _crop([(" ", look.border), (facts.title, title), (" ", look.border)], inner)
    fill = inner - _cells(_plain(label))
    return [("╭─" + "─" * (fill // 2), look.border), *label, ("─" * (fill - fill // 2) + "─╮", look.border)]


def _left(facts: Facts, skin: Skin, look: _Look) -> list[Line]:
    model = facts.model.strip()
    if not model or model.lower() == "unknown":
        lines = [[("no model configured", Style(fg="red", bold=True)), (" ", PLAIN),
                  ("— run /model or hermes setup", look.dim)]]
    else:
        short = model.split("/")[-1].removesuffix(".gguf")
        short = short[:25] + "..." if len(short) > 28 else short
        lines = [[(short, look.accent), (" ", PLAIN), ("·", look.dim), (" ", PLAIN), ("Nous Research", look.dim)]]
    if facts.yolo:
        lines.append([("⚠ YOLO mode", Style(fg="red", bold=True)), (" ", PLAIN),
                      ("— all approval prompts bypassed", look.dim)])
    lines.append([(str(facts.cwd), look.dim)])
    if facts.session_id:
        lines.append([(f"Session: {session_label(facts.session_id)}", look.session)])
    return [[], *_markup(skin.banner_hero or _art("hero.txt")), [], *lines]


def _right(facts: Facts, width: int, look: _Look) -> list[Line]:
    lines: list[Line] = [[("Available Tools", look.heading)]]
    for toolset, names in facts.toolsets[:8]:
        line: Line = [(f"{toolset}:", look.dim), (" ", PLAIN)]
        for i, name in enumerate(_clip_tools(names)):
            if i:
                line.append((", ", PLAIN))
            line.append(("...", Style(dim=True)) if name is None
                        else (name, Style(fg="yellow") if name in facts.waiting else look.text))
        lines.append(line)
    if len(facts.toolsets) > 8:
        lines.append([(f"(and {len(facts.toolsets) - 8} more toolsets...)", look.dim)])
    lines += [[], [("Available Skills", look.heading)]]
    if facts.skills is None:
        lines.append([("Skills toolset disabled", look.dim)])
    elif not facts.skills:
        lines.append([("No skills installed", look.dim)])
    column = max(int(width * 0.6) - 10, 30)
    for category, names in facts.skills or ():
        packed = _pack(names, max(column - len(category) - 2, 20))
        lines.append([(f"{category}:", look.dim), (" ", PLAIN), (packed, look.text)])
    lines.append([])
    if facts.profile:
        lines.append([("Profile:", look.heading), (" ", PLAIN), (facts.profile, look.text)])
    total = sum(len(names) for _, names in facts.skills or ())
    lines.append([(f"{facts.tool_count} tools · {total} skills · /help for commands", look.dim)])
    return lines


def _clip_tools(names: tuple[str, ...]) -> list[str | None]:
    """A toolset's tools cut to about 42 columns; None marks the cut."""
    if len(", ".join(names)) <= 45:
        return list(names)
    out: list[str | None] = []
    used = 0
    for name in names:
        if used + len(name) + 2 > 42:
            out.append(None)
            break
        out.append(name)
        used += len(name) + 2
    return out


def _pack(names: tuple[str, ...], room: int) -> str:
    """Skill names that fit *room* columns, then `+N more` for the rest."""
    parts: list[str] = []
    used = 0
    for i, name in enumerate(names):
        need = (2 if parts else 0) + len(name)
        after = len(names) - i - 1
        if parts and used + need + (len(f", +{after} more") if after else 0) > room:
            parts.append(f"+{len(names) - len(parts)} more")
            break
        parts.append(name)
        used += need
    return ", ".join(parts)


def _compact(facts: Facts, width: int, skin: Skin) -> list[Line]:
    """Main's narrow-terminal box (its rows are two cells narrower than its rules, as on main)."""
    border = Style(fg=skin.color("banner_border", "#FFD700"), bold=True)
    title = Style(fg=skin.color("banner_title", "#FFBF00"))
    dim = Style(fg=skin.color("banner_dim", "#B8860B"), dim=True)
    tiny = "☤ NOUS HERMES" if skin.name == "default" else skin.brand("agent_name", "Hermes Agent")
    w = min(width - 2, 88)
    if w < 30:
        return [[], [(tiny, title), (" ", PLAIN), ("- Nous Research", dim)], []]
    content = w - 4
    rows = [(facts.tagline.replace("{name}", tiny), title), (facts.title, dim)]
    body = [[("║", border), (" ", PLAIN), (text[:content].ljust(content), style), (" ", PLAIN), ("║", border)]
            for text, style in rows]
    return [[], [("╔" + "═" * w + "╗", border)], *body, [("╚" + "═" * w + "╝", border)], []]


# -- color ----------------------------------------------------------------------------------------

_STANDARD = ((0, 0, 0), (170, 0, 0), (0, 170, 0), (170, 85, 0), (0, 0, 170), (170, 0, 170), (0, 170, 170),
             (170, 170, 170), (85, 85, 85), (255, 85, 85), (85, 255, 85), (255, 255, 85), (85, 85, 255),
             (255, 85, 255), (85, 255, 255), (255, 255, 255))


def _paint(line: Line, color: bool, palette: str) -> str:
    if not color:
        return _plain(line)
    out = []
    for style, group in itertools.groupby(line, key=lambda span: span[1]):
        text = "".join(t for t, _ in group)
        codes = [code for on, code in ((style.bold, "1"), (style.dim, "2")) if on]
        if style.fg:
            codes.append(_fg(style.fg, palette))
        chunk = f"\x1b[{';'.join(codes)}m{text}\x1b[0m" if codes else text
        out.append(f"\x1b]8;;{style.link}\x1b\\{chunk}\x1b]8;;\x1b\\" if style.link else chunk)
    return "".join(out)


def _fg(color: str, palette: str) -> str:
    """The SGR foreground for *color* in the terminal's *palette*."""
    if color in _NAMES:
        return str(30 + _NAMES.index(color))
    try:
        r, g, b = (int(color.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        return "39"
    if palette == "truecolor":
        return f"38;2;{r};{g};{b}"
    if palette == "256":
        return f"38;5;{_eight_bit(r, g, b)}"
    number = min(range(16), key=lambda i: _distance((r, g, b), _STANDARD[i]))
    return str(30 + number if number < 8 else 90 + number - 8)


def _eight_bit(r: int, g: int, b: int) -> int:
    """The 256-color index for an RGB color: a gray ramp step for near-grays, else the 6x6x6 cube."""
    high, low = max(r, g, b) / 255, min(r, g, b) / 255
    light = (high + low) / 2
    spread = high - low
    saturation = 0.0 if not spread else spread / (high + low) if light <= 0.5 else spread / (2 - high - low)
    if saturation < 0.15:
        gray = round(light * 25.0)
        return 16 if gray == 0 else 231 if gray == 25 else 231 + gray

    def step(v: int) -> int:
        return round(v / 95 if v < 95 else 1 + (v - 95) / 40)

    return 16 + 36 * step(r) + 6 * step(g) + step(b)


def _distance(a: tuple[int, int, int], b: tuple[int, int, int]) -> float:
    """Perceptual distance between two colors (the weighted "redmean" formula)."""
    mean = (a[0] + b[0]) // 2
    dr, dg, db = a[0] - b[0], a[1] - b[1], a[2] - b[2]
    return ((((512 + mean) * dr * dr) >> 8) + 4 * dg * dg + (((767 - mean) * db * db) >> 8)) ** 0.5


def session_label(session_id: str) -> str:
    """Main's banner label for a session: the first 8 hex digits of a `local-` id, else the id."""
    rest = session_id.removeprefix("local-")
    return rest[:8] if rest != session_id and len(rest) == 64 else session_id
