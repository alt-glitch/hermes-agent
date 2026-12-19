"""The learning graph drawn for a terminal: a timeline bar chart of the learned skills and memories (one row
per day, month or year, oldest at the top), numbered markers tied to "charted signal" rows, and a cumulative
trajectory under it. `main`'s `agent/learning_graph_render.py`, itself a port of the desktop Star Map's time
axis and colours (`apps/desktop/src/app/starmap`), read from the typed graph.

A frame is rows of `Run`s: text, the ink it is drawn in, how bright (the run's alpha over the background), and
an optional colour that replaces the ink's (a skill bar takes its category's hue). The caller maps ink and
alpha onto its palette (`palette`, `fade`). Pure: no I/O, no clock.
"""

import math
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import NamedTuple

from hermes.tools.knowledge.journey.types import LearningGraph, LearningNode, MemoryNode, NodeId, SkillNode

LEAD_IN = 0.06
"""The desktop's `time-axis.ts` LEAD_IN: the oldest node sits just off recency 0."""
# The desktop's AGE_GRADIENT: old rows quiet, recent rows bright.
AGE_OLD_INK, AGE_MID_INK, AGE_NEW_INK, AGE_MID = 0.42, 0.74, 0.95, 0.52
SKILL_GLYPH, MEMORY_GLYPH = "●", "◆"
"""The desktop's node shapes: a skill is a circle, a memory a diamond."""
_MARKER_KEYS = "123456789abc"
_MAX_MARKERS = 6


class Ink(StrEnum):
    """What a run is drawn in; `palette` gives each its colour."""

    BG = "bg"
    SKILL = "skill"
    MEMORY = "memory"
    LABEL = "label"
    DIM = "dim"


class Run(NamedTuple):
    text: str
    ink: Ink
    alpha: float = 1.0
    color: str | None = None
    """A `#RRGGBB` drawn instead of the ink's colour (faded by the same alpha)."""


type Row = tuple[Run, ...]


@dataclass(frozen=True, slots=True)
class Card:
    """How one node reads in a label row: its glyph, its label cut to 26 characters, and what it is."""

    glyph: str
    label: str
    meta: str
    ink: Ink


@dataclass(frozen=True, slots=True)
class Marker:
    """A numbered marker on a timeline row and the node it stands for."""

    key: str
    card: Card
    alpha: float


@dataclass(frozen=True, slots=True)
class Frame:
    grid: tuple[Row, ...]
    date: str
    """The playhead's date, `unknown` when the graph has no spread of dates."""
    reveal: float
    visible: int
    """How many nodes the revealed rows hold."""
    markers: tuple[Marker, ...] = ()


@dataclass(frozen=True, slots=True)
class LegendItem:
    glyph: str
    label: str
    ink: Ink | None = None
    color: str = ""
    """A category's hue; empty for the `+N` more item and for the skill/memory legend (drawn in their ink)."""


def _clamp(v: float, lo: float, hi: float) -> float:
    return lo if v < lo else min(v, hi)


def _lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def _smoothstep(p: float) -> float:
    p = _clamp(p, 0.0, 1.0)
    return p * p * (3 - 2 * p)


def _utc(ts: float) -> datetime:
    return datetime.fromtimestamp(ts, tz=UTC)


def _lead_in(ratio: float) -> float:
    return LEAD_IN + (1 - LEAD_IN) * ratio


def _visible_count(reveal: float, n: int) -> int:
    return int(_clamp(math.ceil(reveal * n), 0, n))


def _label(node: LearningNode) -> str:
    """The node's whole label: a skill's name, a memory's first line (its id when that is empty)."""
    text = node.label if isinstance(node, MemoryNode) else node.id
    return (text or node.id or "unknown").strip()


def _stamp(node: LearningNode) -> float | None:
    return None if node.timestamp is None else float(node.timestamp)


def recency_ink(rec: float) -> float:
    """The desktop's `recencyInk`: a node's age (0 oldest, 1 newest) as the alpha it is drawn at."""
    t = _clamp(rec, 0.0, 1.0)
    if t <= AGE_MID:
        return _lerp(AGE_OLD_INK, AGE_MID_INK, _smoothstep(t / AGE_MID))
    return _lerp(AGE_MID_INK, AGE_NEW_INK, _smoothstep((t - AGE_MID) / (1 - AGE_MID)))


def format_date(ts: float | None) -> str:
    """`9 Dec 2025` (UTC); `unknown` for no stamp, a zero stamp, or one out of range."""
    try:
        dt = _utc(float(ts)) if ts else None
    except (ValueError, OSError, OverflowError):
        dt = None
    return f"{dt.day} {dt.strftime('%b %Y')}" if dt else "unknown"


@dataclass(frozen=True, slots=True)
class Recency:
    """Each node's place in time from 0 to 1 (after the lead-in), and the span it was measured on."""

    by_node: dict[NodeId, float]
    timed: bool
    """The nodes' dates spread: when they do not, each node's place is its rank."""
    min_ts: float | None
    max_ts: float | None


def compute_recency(nodes: Iterable[LearningNode]) -> Recency:
    """The desktop's `computeRecency`: by date when the dates spread, else by rank, so every node still
    gets a place of its own."""
    nodes = list(nodes)
    known = [t for t in map(_stamp, nodes) if t is not None]
    min_ts, max_ts = (min(known), max(known)) if known else (None, None)
    timed = min_ts is not None and max_ts is not None and max_ts > min_ts
    ordered = sorted(nodes, key=lambda n: (s if (s := _stamp(n)) is not None else math.inf, n.id))
    last = max(len(ordered) - 1, 1)
    rank = {n.id: (i / last if len(ordered) > 1 else 0.0) for i, n in enumerate(ordered)}
    span = max_ts - min_ts if timed and min_ts is not None and max_ts is not None else 0.0

    def place(node: LearningNode) -> float:
        ts = _stamp(node)
        ratio = (ts - min_ts) / span if span and min_ts is not None and ts is not None else rank.get(node.id, 0.0)
        return _lead_in(_clamp(ratio, 0.0, 1.0))

    return Recency({n.id: place(n) for n in nodes}, timed, min_ts, max_ts)


def _date_at(rec: Recency, reveal: float) -> float | None:
    lo, hi = rec.min_ts, rec.max_ts
    return None if not rec.timed or lo is None or hi is None else round(lo + _clamp(reveal, 0, 1) * (hi - lo))


# Colour: the desktop's color.ts, so memory ink and the age fade read as they do there.

def hex_to_rgb(s: str) -> tuple[int, int, int]:
    """`#RGB` or `#RRGGBB`; anything else reads as gold (`#FFD700`)."""
    s = s.strip().lstrip("#")
    if len(s) == 3:
        s = "".join(c * 2 for c in s)
    try:
        return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
    except (ValueError, IndexError):
        return 255, 215, 0


def rgb_to_hex(c: tuple[float, float, float]) -> str:
    return "#{:02X}{:02X}{:02X}".format(*(int(_clamp(v, 0, 255)) for v in c))


def mix_rgb(a: tuple[int, int, int], b: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    k = _clamp(t, 0.0, 1.0)
    return round(_lerp(a[0], b[0], k)), round(_lerp(a[1], b[1], k)), round(_lerp(a[2], b[2], k))


def _rgb_to_hsl(c: tuple[int, int, int]) -> tuple[float, float, float]:
    r, g, b = (x / 255 for x in c)
    mx, mn = max(r, g, b), min(r, g, b)
    light, d = (mx + mn) / 2, mx - mn
    if not d:
        return 0.0, 0.0, light
    s = d / (2 - mx - mn) if light > 0.5 else d / (mx + mn)
    if mx == r:
        h = (g - b) / d + (6 if g < b else 0)
    elif mx == g:
        h = (b - r) / d + 2
    else:
        h = (r - g) / d + 4
    return h * 60, s, light


# A hue's sextant -> (r, g, b) as a permutation of (chroma, x, 0).
_HUE_SEXTANTS: tuple[Callable[[float, float], tuple[float, float, float]], ...] = (
    lambda c, x: (c, x, 0.0), lambda c, x: (x, c, 0.0), lambda c, x: (0.0, c, x),
    lambda c, x: (0.0, x, c), lambda c, x: (x, 0.0, c), lambda c, x: (c, 0.0, x),
)


def _hsl_to_rgb(h: float, s: float, light: float) -> tuple[int, int, int]:
    hue = ((h % 360) + 360) % 360
    c = (1 - abs(2 * light - 1)) * s
    x, m = c * (1 - abs(((hue / 60) % 2) - 1)), light - c / 2
    r, g, b = _HUE_SEXTANTS[min(int(hue // 60), 5)](c, x)
    return round((r + m) * 255), round((g + m) * 255), round((b + m) * 255)


def palette(primary_hex: str, *, dark: bool = True) -> dict[Ink, str]:
    """The desktop's `computePalette`, the part a terminal needs: memories (which open) in the primary's
    ink, skills (which do not) in a muted complement."""
    primary = hex_to_rgb(primary_hex)
    base, bg = ((255, 255, 255), (8, 8, 12)) if dark else ((0, 0, 0), (250, 250, 250))
    h, s, light = _rgb_to_hsl(primary)
    return {
        Ink.MEMORY: rgb_to_hex(mix_rgb(primary, base, 0.12 if dark else 0.18)),
        Ink.SKILL: rgb_to_hex(mix_rgb(_hsl_to_rgb(h + 165, max(s, 0.5), _clamp(light, 0.5, 0.7)), bg, 0.45)),
        Ink.LABEL: rgb_to_hex(mix_rgb(base, bg, 0.35)),
        Ink.DIM: rgb_to_hex(mix_rgb(base, bg, 0.7)),
        Ink.BG: rgb_to_hex(bg),
    }


def fade(colors: dict[Ink, str], color: str | None, alpha: float) -> str | None:
    """*color* drawn at *alpha* over the palette's background."""
    if not color:
        return None
    if alpha >= 0.999:
        return color
    return rgb_to_hex(mix_rgb(hex_to_rgb(colors[Ink.BG]), hex_to_rgb(color), alpha))


def _score(node: LearningNode, stamp: float) -> float:
    """Which node of a row gets its marker. `main` passes the node's timestamp here where the desktop
    passes its recency, so within a row the latest node wins; kept as it is so the same node is charted."""
    if isinstance(node, MemoryNode):
        return 3.5 + stamp
    return stamp * 2 + math.sqrt(max(0.0, float(node.use_count))) + (2.0 if node.pinned else 0.0)


def card(node: LearningNode) -> Card:
    text, date = _label(node), format_date(_stamp(node))
    label = text if len(text) <= 26 else text[:23].rstrip() + "…"
    if isinstance(node, MemoryNode):
        meta = f"{'profile memory' if node.source == 'profile' else 'memory'} · {date}"
        return Card(MEMORY_GLYPH, label, meta, Ink.MEMORY)
    parts = [node.category or "skill", date]
    parts += [f"x{node.use_count}"] if node.use_count else []
    parts += ["pinned"] if node.pinned else []
    return Card(SKILL_GLYPH, label, " · ".join(parts), Ink.SKILL)


def _skill_categories(nodes: Iterable[LearningNode]) -> Counter[str]:
    return Counter(n.category or "skill" for n in nodes if isinstance(n, SkillNode))


@dataclass(slots=True)
class _Bucket:
    """One timeline row: a day, month, year or an even slice of time, and the nodes in it."""

    label: str
    ts: float
    rec: float = 1.0
    nodes: list[LearningNode] = field(default_factory=list)

    @property
    def memories(self) -> int:
        return sum(isinstance(n, MemoryNode) for n in self.nodes)

    @property
    def skills(self) -> int:
        return len(self.nodes) - self.memories

    @property
    def total(self) -> int:
        return len(self.nodes)

    def category(self) -> str | None:
        """The category most of its skills are in (the first seen of a tie)."""
        counts = _skill_categories(self.nodes)
        return max(counts, key=lambda k: counts[k]) if counts else None


def _period(ts: float, granularity: str) -> tuple[tuple[int, ...], str]:
    dt = _utc(ts)
    if granularity == "day":
        return (dt.year, dt.month, dt.day), f"{dt.day} {dt.strftime('%b')}"
    if granularity == "month":
        return (dt.year, dt.month), dt.strftime("%b %Y")
    return (dt.year,), dt.strftime("%Y")


def _fill_even(buckets: list[_Bucket], nodes: Iterable[LearningNode], rec: Recency) -> None:
    """Each node into the slice its recency falls in, order kept."""
    for node in nodes:
        at = int(_clamp(math.floor(rec.by_node.get(node.id, 0.0) * len(buckets)), 0, len(buckets) - 1))
        buckets[at].nodes.append(node)


def _buckets(nodes: list[LearningNode], rec: Recency, max_rows: int) -> list[_Bucket]:
    """The rows, oldest first, at the finest of day, month, year that fits (days up to 32 rows always:
    a month day by day beats one bar), else even slices of the span."""
    if not nodes:
        return []
    if not rec.timed:
        buckets = [_Bucket(f"#{i + 1}", float(i)) for i in range(min(max_rows, len(nodes)))]
        _fill_even(buckets, sorted(nodes, key=lambda n: rec.by_node.get(n.id, 0.0)), rec)
        return buckets
    chosen: list[_Bucket] | None = None
    for granularity in ("day", "month", "year"):
        groups: dict[tuple[int, ...], _Bucket] = {}
        for node in nodes:
            if (ts := _stamp(node)) is not None:
                key, label = _period(ts, granularity)
                groups.setdefault(key, _Bucket(label, ts)).nodes.append(node)
        if len(groups) <= max_rows or (granularity == "day" and len(groups) <= 32):
            chosen = [groups[key] for key in sorted(groups)]
            break
    min_ts, max_ts = rec.min_ts, rec.max_ts
    if chosen is None:
        n_bins = max(1, max_rows)
        stops = (min_ts + (i / max(1, n_bins - 1)) * (max_ts - min_ts) if min_ts and max_ts else float(i)
                 for i in range(n_bins))
        chosen = [_Bucket(format_date(ts), ts) for ts in stops]
        _fill_even(chosen, nodes, rec)
    span = max_ts - min_ts if min_ts is not None and max_ts is not None and max_ts > min_ts else 0
    for bucket in chosen:
        bucket.rec = _lead_in((bucket.ts - min_ts) / span) if span and min_ts is not None else 1.0
    return chosen


def _category_counts(graph: LearningGraph) -> list[tuple[str, int]]:
    clusters = [(c.category, c.count) for c in graph.clusters if c.category and c.category != "memory"]
    return clusters or sorted(_skill_categories(graph.nodes).items(), key=lambda kv: (-kv[1], kv[0]))


def category_colors(graph: LearningGraph) -> dict[str, str]:
    """A hue per skill category, golden-angle apart so neighbours never share one (the theme does not
    change them)."""
    return {cat: rgb_to_hex(_hsl_to_rgb((i * 137.508) % 360, 0.55, 0.62))
            for i, (cat, _count) in enumerate(_category_counts(graph))}


def category_legend(graph: LearningGraph, limit: int = 4) -> list[LegendItem]:
    colors, cats = category_colors(graph), _category_counts(graph)
    items = [LegendItem("●", f"{cat} ({count})", color=colors.get(cat, "")) for cat, count in cats[:limit]]
    return items + ([LegendItem("·", f"+{len(cats) - limit}")] if len(cats) > limit else [])


def _trajectory(buckets: list[_Bucket], width: int, reveal: float) -> Row:
    """The cumulative learning curve as a star path."""
    if not buckets:
        return ()
    total, cells, acc, last = sum(b.total for b in buckets) or 1, [" "] * width, 0, 0
    for b in buckets[:_visible_count(reveal, len(buckets))]:
        acc += b.total
        p = round((acc / total) * (width - 1))
        for x in range(min(last, p), max(last, p) + 1):
            if 0 <= x < width and cells[x] == " ":
                cells[x] = "·"
        if 0 <= p < width:
            cells[p] = "✦"
        last = p
    return Run("trajectory ", Ink.LABEL, 0.55), Run("".join(cells), Ink.SKILL, 0.48)


def _bar_lengths(bucket: _Bucket, max_total: int, bar_w: int) -> tuple[int, int, int]:
    """(bar, skill, memory) cells; a kind the row has never rounds to none."""
    bar_len = max(1, round((bucket.total / max_total) * bar_w)) if bucket.total else 0
    skill_len = max(1, round((bucket.skills / bucket.total) * bar_len)) if bucket.skills else 0
    if bucket.memories and skill_len == bar_len > 1:
        skill_len = bar_len - 1
    return bar_len, skill_len, bar_len - skill_len


def frame(graph: LearningGraph, *, cols: int = 80, rows: int = 16, reveal: float = 1.0) -> Frame:
    """The timeline at *reveal* (0 the oldest row, 1 all of them) in *cols* x *rows* cells."""
    reveal, cols, rows = _clamp(reveal, 0.0, 1.0), max(44, cols), max(14, rows)
    nodes = list(graph.nodes)
    if not nodes:
        return Frame(((Run("no learning yet — keep using Hermes and it maps out here", Ink.DIM, 0.7),),),
                     "", reveal, 0)
    rec, colors = compute_recency(nodes), category_colors(graph)
    buckets = _buckets(nodes, rec, max_rows=max(4, rows - 3))
    shown = _visible_count(reveal, len(buckets))
    max_total = max((b.total for b in buckets), default=1) or 1
    label_w = min(9, max(len(b.label) for b in buckets))
    bar_w = max(14, cols - label_w - 16)
    grid: list[Row] = []
    markers: list[Marker] = []
    visible = 0
    for i, bucket in enumerate(buckets[:shown]):
        visible += bucket.total
        ink, cat = recency_ink(bucket.rec), bucket.category()
        bar_len, skill_len, memory_len = _bar_lengths(bucket, max_total, bar_w)
        cat_hex = colors.get(cat) if cat else None
        row = [Run(f"{bucket.label:>{label_w}} ", Ink.LABEL, ink), Run("│ ", Ink.DIM, 0.55)]
        if bucket.nodes and len(markers) < _MAX_MARKERS:
            key = _MARKER_KEYS[len(markers)]
            best = max(bucket.nodes, key=lambda n: _score(n, _stamp(n) or bucket.ts))
            markers.append(Marker(key, card(best), round(ink, 3)))
            row.append(Run(key, Ink.LABEL, 0.95))
        elif bucket.total:
            row.append(Run("✦", Ink.SKILL, ink, cat_hex) if bucket.skills else Run("◆", Ink.MEMORY, ink))
        # The skill bar in the row's main category's hue (a heatmap of what was learned).
        if skill_len:
            row.append(Run("━" * skill_len, Ink.SKILL, ink, cat_hex))
        if memory_len:
            bar = "◆" if memory_len == 1 else "◆" + "━" * (memory_len - 2) + "◆"
            row.append(Run(bar, Ink.MEMORY, max(0.65, ink)))
        if bar_len < bar_w:
            row.append(Run(" " * (bar_w - bar_len), Ink.BG))
        row += [Run("  ", Ink.BG), Run(str(bucket.skills), Ink.SKILL, max(0.72, ink))]
        if bucket.memories:
            row += [Run("+", Ink.DIM, 0.6), Run(str(bucket.memories), Ink.MEMORY, max(0.72, ink))]
        if i == shown - 1:
            row.append(Run("  ◀ now", Ink.LABEL, 0.9))
        elif bucket.total == max_total and max_total > 1:
            row.append(Run("  ☄ peak", Ink.LABEL, 0.75))
        grid.append(tuple(row))
    grid += [() for _ in buckets[shown:]]   # rows not revealed yet stay blank
    grid.append((Run(" " * (label_w + 2), Ink.BG), *_trajectory(buckets, max(12, cols - label_w - 13), reveal)))
    return Frame(tuple(grid), format_date(_date_at(rec, reveal)), reveal, visible, tuple(markers))


def legend(graph: LearningGraph) -> list[LegendItem]:
    memories = sum(isinstance(n, MemoryNode) for n in graph.nodes)
    return [LegendItem(SKILL_GLYPH, f"skills ({len(graph.nodes) - memories})", Ink.SKILL),
            LegendItem(MEMORY_GLYPH, f"memories ({memories})", Ink.MEMORY)]


def axis(graph: LearningGraph) -> tuple[str, str]:
    """The dates under the first and last row (`oldest`, `now` when the graph has no spread of dates)."""
    rec = compute_recency(graph.nodes)
    return (format_date(rec.min_ts), format_date(rec.max_ts)) if rec.timed else ("oldest", "now")


def _peak_day(graph: LearningGraph) -> str | None:
    periods = [_period(ts, "day") for ts in map(_stamp, graph.nodes) if ts is not None]
    counts, labels = Counter(key for key, _label in periods), dict(periods)
    if not counts:
        return None
    best = max(counts, key=lambda k: counts[k])
    return f"busiest day {labels[best]} · {counts[best]} learned"


def summary(graph: LearningGraph) -> list[str]:
    s = graph.stats
    lines = [f"{s.learned_skills} learned skills · {s.memory_nodes} memories · {s.related_edges} skill links"]
    extra = [f"{s.memory_skill_edges} memory↔skill links"] if s.memory_skill_edges else []
    extra += [peak] if (peak := _peak_day(graph)) else []
    return lines + ([" · ".join(extra)] if extra else [])
