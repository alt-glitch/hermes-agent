"""`hermes journey`: what Hermes has learned, on a timeline (`main`'s `hermes_cli/journey.py`). The graph and
its edits are the journey's (`hermes.tools.knowledge.journey`); this draws it with Rich, lists its node ids,
and deletes or edits one node after asking.

Colours come from the default skin's primary, as `main`'s command draws them: its skin engine is not set up
for a subcommand, so `display.skin` does not reach this view there either.
"""

import json
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import TYPE_CHECKING

from rich.console import Console, Group
from rich.live import Live
from rich.markup import escape
from rich.text import Text

from hermes.cli.commands.config import effective
from hermes.core.skins import load as load_skin
from hermes.plugins import profile_skill_dirs
from hermes.tools.knowledge.journey import graph, node
from hermes.tools.knowledge.journey.timeline import (
    Ink,
    Run,
    axis,
    category_legend,
    format_date,
    frame,
    hex_to_rgb,
    legend,
    mix_rgb,
    palette,
    rgb_to_hex,
    summary,
)
from hermes.tools.knowledge.journey.timeline import fade as fade_over
from hermes.tools.knowledge.journey.types import (
    JourneyError,
    LearningGraph,
    LearningNode,
    MemoryNode,
    NodeDetail,
    NodeId,
)
from hermes.tools.knowledge.skills import SkillSettings

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.cli.table.journey import Delete, Edit, List, Show
    from hermes.core.config.store import Config

_TITLE_COLOR = "#E8C463"
_SIGNAL_MIN_CONTRAST = 4.5
_PLAY_FRAMES = 42


class _Look:
    """The palette a view is drawn in: the default skin's primary over a dark background."""

    def __init__(self, color: bool) -> None:
        skin = load_skin("default")
        self.color = color
        self.colors = palette(skin.color("ui_primary", "") or skin.color("banner_title", "#FFD700"))

    def ink(self, ink: Ink, alpha: float, override: str | None = None) -> str | None:
        return fade_over(self.colors, override or self.colors[ink], alpha) if self.color else None

    def plain(self, style: str) -> str | None:
        return style if self.color else None

    def readable(self, ink: Ink, alpha: float) -> str | None:
        """The ink at *alpha*, lifted toward white until it reads against the background (a charted signal's
        label must not fade out with its age)."""
        faded = self.ink(ink, alpha)
        return _ensure_contrast(faded, self.colors[Ink.BG], _SIGNAL_MIN_CONTRAST) if faded else None


def _luminance(rgb: tuple[int, int, int]) -> float:
    def channel(value: int) -> float:
        n = value / 255
        return n / 12.92 if n <= 0.03928 else ((n + 0.055) / 1.055) ** 2.4

    red, green, blue = map(channel, rgb)
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def _contrast(a: tuple[int, int, int], b: tuple[int, int, int]) -> float:
    high, low = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def _ensure_contrast(color: str, background: str, minimum: float) -> str:
    fg, bg = hex_to_rgb(color), hex_to_rgb(background)
    if _contrast(fg, bg) >= minimum:
        return color
    pole = (0, 0, 0) if _luminance(bg) > 0.5 else (255, 255, 255)
    for step in range(1, 21):
        candidate = mix_rgb(fg, pole, step * 0.05)
        if _contrast(candidate, bg) >= minimum:
            return rgb_to_hex(candidate)
    return rgb_to_hex(pole)


def _text(row: tuple[Run, ...], look: _Look) -> Text:
    text = Text()
    for run in row:
        text.append(run.text, style=look.ink(run.ink, run.alpha, run.color))
    return text


def _view(learned: LearningGraph, look: _Look, *, cols: int, rows: int, reveal: float) -> Group:
    lines = summary(learned)
    inner = max(24, cols - 2)              # every line is indented by 2
    shown = frame(learned, cols=inner, rows=max(6, rows - 10 - len(lines)), reveal=reveal)
    st = look.plain
    title = Text()
    title.append("✦ Journey ", style=st(f"bold {_TITLE_COLOR}"))
    title.append("· learned skills & memories over time", style=st("grey62"))
    parts: list[Text] = [title]
    key = Text("  ")
    for i, item in enumerate(legend(learned)):
        key.append("   " if i else "")
        key.append(item.glyph + " ", style=look.ink(item.ink, 1.0) if item.ink else None)
        key.append(item.label, style=st("grey62"))
    parts.append(key)
    if categories := category_legend(learned):
        line = Text("  ")
        for i, item in enumerate(categories):
            line.append("  " if i else "")
            line.append(item.glyph + " ", style=(item.color or None) if look.color else None)
            line.append(item.label, style=st("grey54"))
        parts.append(line)
    parts.append(Text(""))
    for row in shown.grid:
        line = _text(row, look)
        line.pad_left(2)
        parts.append(line)
    start, end = axis(learned)
    dates = Text("  ")
    dates.append(start, style=st("grey54"))
    dates.append(" " * max(1, inner - len(start) - len(end)))
    dates.append(end, style=st("grey54"))
    parts.append(dates)
    foot = Text("  ")
    foot.append("◷ ", style=st("grey54"))
    foot.append(shown.date or "—", style=st(_TITLE_COLOR))
    foot.append(f"   {shown.visible}/{len(learned.nodes)} revealed · {round(shown.reveal * 100)}%", style=st("grey54"))
    parts.append(foot)
    if shown.markers:
        parts += [Text(""), Text("  charted signals", style=st("grey62") or "")]
        for marker in shown.markers:
            row = Text("  ")
            row.append(f"{marker.key} ", style=st("grey70"))
            signal = look.readable(marker.card.ink, marker.alpha)
            row.append(f"{marker.card.glyph} ", style=signal)
            row.append(marker.card.label, style=signal)
            meta = marker.card.meta
            row.append(f"  {meta if len(meta) <= 32 else meta[:29] + '…'}", style=st("grey54"))
            parts.append(row)
    parts += [Text("  " + line, style=st("grey62") or "") for line in lines]
    return Group(*parts)


def _console(*, color: bool, force: bool, width: int | None = None) -> Console:
    """`force` writes truecolor escapes into a captured stream: the interactive CLI takes the output and
    draws it itself."""
    if force:
        return Console(no_color=not color, width=width, force_terminal=True, color_system="truecolor")
    return Console(no_color=not color, width=width)


def _settings(ctx: Context[object], config: Config) -> SkillSettings:
    cwd = Path.cwd()
    return SkillSettings.parse(ctx.home, config, ctx.environ,
                               plugin_dirs=profile_skill_dirs(ctx.home, config, ctx.environ, cwd))


def _graph(ctx: Context[object]) -> LearningGraph:
    return graph.learning_graph(ctx.home, _settings(ctx, effective.config(ctx, "hermes journey")))


def _payload(learned: LearningGraph) -> dict[str, object]:
    """The graph as `main`'s `build_learning_graph` returns it (the desktop's old wire shape)."""
    def entry(n: LearningNode) -> dict[str, object]:
        if isinstance(n, MemoryNode):
            return {"id": n.id, "label": n.label, "kind": "memory", "memorySource": n.source,
                    "timestamp": n.timestamp, "category": "memory", "useCount": 0, "state": "active",
                    "createdBy": "memory", "pinned": False}
        return {"id": n.id, "label": n.id, "kind": "skill", "timestamp": n.timestamp, "category": n.category,
                "useCount": n.use_count, "state": n.state, "createdBy": n.created_by, "pinned": n.pinned}

    s = learned.stats
    return {
        "nodes": [entry(n) for n in learned.nodes],
        "edges": [{"source": e.source, "target": e.target} for e in learned.edges],
        "clusters": [{"category": c.category, "count": c.count} for c in learned.clusters],
        "memory": [{"source": c.source, "timestamp": c.timestamp, "title": c.title, "body": c.body,
                    "fingerprint": c.fingerprint} for c in learned.memory],
        "stats": {"nodes": s.nodes, "related_edges": s.related_edges, "edges_per_node": s.edges_per_node,
                  "linked_nodes": s.linked_nodes, "isolated_pct": s.isolated_pct, "categories": s.categories,
                  "agent_created": s.agent_created, "used": s.used,
                  "top_categories": [[c.category, c.count] for c in s.top_categories],
                  "memory_nodes": s.memory_nodes, "memory_skill_edges": s.memory_skill_edges,
                  "learned_skills": s.learned_skills},
    }


def _size(width: int | None, height: int | None) -> tuple[int, int]:
    size = shutil.get_terminal_size((90, 30))
    return max(40, width or size.columns), max(10, height or size.lines)


def show(ctx: Context[Show]) -> int:
    args = ctx.args
    color = not args.no_color
    if args.json:
        Console(no_color=not color).print_json(json.dumps(_payload(_graph(ctx))))
        return 0
    learned = _graph(ctx)
    cols, rows = _size(args.width, args.height)
    console = _console(color=color, force=args.force_color, width=cols)
    if not learned.nodes:
        console.print("[grey62]No learning yet — use Hermes a while and your learned skills and "
                      "memories will start mapping out here.[/grey62]")
        return 0
    look = _Look(color)
    if args.play:
        return _play(console, learned, look, cols=cols, rows=rows, fps=args.fps)
    reveal = min(max(args.reveal, 0.0), 1.0)
    console.print(_view(learned, look, cols=cols, rows=rows, reveal=reveal))
    return 0


def _play(console: Console, learned: LearningGraph, look: _Look, *, cols: int, rows: int, fps: int) -> int:
    delay = 1.0 / max(1, min(60, fps))
    try:
        with Live(console=console, refresh_per_second=max(1, fps), screen=False) as live:
            for i in range(_PLAY_FRAMES):
                live.update(_view(learned, look, cols=cols, rows=rows, reveal=i / (_PLAY_FRAMES - 1)))
                time.sleep(delay)
            live.update(_view(learned, look, cols=cols, rows=rows, reveal=1.0))
    except KeyboardInterrupt:
        console.print("[grey54]interrupted[/grey54]")
        return 130
    return 0


def list_nodes(ctx: Context[List]) -> int:
    console = _console(color=not ctx.args.no_color, force=ctx.args.force_color)
    nodes = sorted(_graph(ctx).nodes, key=lambda n: n.timestamp or 0)
    if not nodes:
        console.print("[grey62]No learning yet.[/grey62]")
        return 0
    for n in nodes:
        glyph, label = ("◆", n.label) if isinstance(n, MemoryNode) else ("●", n.id)
        console.print(f"[grey54]{escape(n.id)}[/grey54]  {glyph} {escape(label)}  "
                      f"[grey54]{format_date(n.timestamp)}[/grey54]")
    return 0


def _lookup(ctx: Context[object], settings: SkillSettings, name: str) -> NodeDetail | None:
    try:
        return node.node_detail(ctx.home, settings, NodeId(name))
    except JourneyError as error:
        print(f"  {error}")
        return None


def delete(ctx: Context[Delete]) -> int:
    config = effective.config(ctx, "hermes journey delete")
    settings = _settings(ctx, config)
    found = _lookup(ctx, settings, ctx.args.node)
    if found is None:
        return 1
    if not ctx.args.yes:
        try:
            if input(f"  Delete {found.label!r}? [y/N] ").strip().lower() not in ("y", "yes"):
                print("  aborted")
                return 1
        except (EOFError, KeyboardInterrupt):
            print("\n  aborted")
            return 1
    try:
        print(f"  {node.delete_node(ctx.home, settings, config, NodeId(ctx.args.node))}")
    except JourneyError as error:
        print(f"  {error}")
        return 1
    return 0


def edit(ctx: Context[Edit]) -> int:
    config = effective.config(ctx, "hermes journey edit")
    settings = _settings(ctx, config)
    found = _lookup(ctx, settings, ctx.args.node)
    if found is None:
        return 1
    edited = _in_editor(ctx, found.content, suffix=".md" if found.kind == "skill" else ".txt")
    if edited is None or edited.strip() == found.content.strip():
        print("  no changes")
        return 0
    try:
        print(f"  {node.edit_node(ctx.home, settings, config, NodeId(ctx.args.node), edited, found.revision)}")
    except JourneyError as error:
        print(f"  {error}")
        return 1
    return 0


def _in_editor(ctx: Context[object], initial: str, *, suffix: str) -> str | None:
    """The text after the person's editor (`$EDITOR`, `$VISUAL`, else vi) saved it; None when it could not
    start or the file could not be read back."""
    editor = ctx.environ.get("EDITOR") or ctx.environ.get("VISUAL") or "vi"
    with tempfile.NamedTemporaryFile("w", suffix=suffix, delete=False, encoding="utf-8") as handle:
        handle.write(initial)
        path = handle.name
    try:
        subprocess.call([*editor.split(), path])
        with open(path, encoding="utf-8-sig") as handle:
            return handle.read()
    except OSError as error:
        print(f"  editor failed: {error}")
        return None
    finally:
        Path(path).unlink(missing_ok=True)

