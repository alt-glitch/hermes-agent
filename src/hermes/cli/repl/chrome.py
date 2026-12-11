"""The live chrome under the conversation: the composer's rules (the top one carries the spinner and
the session title), the prompt and its placeholder, and the status line. Every function is pure:
a `Snapshot` of what the chrome shows in, prompt_toolkit fragments out. The glyph layout puts the
status line under the composer with key hints; `classic` puts a `│`-separated bar above it.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from hermes.cli.repl.markdown import width as cells

if TYPE_CHECKING:
    from hermes.cli.repl.skins import Skin

Fragments = list[tuple[str, str]]
Strings = Callable[..., str]

SPIN = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
_SB, _DIM, _STRONG = "class:status-bar", "class:status-bar-dim", "class:status-bar-strong"
_RULE = "class:input-rule"


@dataclass(frozen=True, slots=True)
class Snapshot:
    """What the chrome shows at one moment."""

    width: int
    model: str
    busy: bool
    busy_mode: str                     # interrupt | queue | steer
    session_seconds: float
    prompt_seconds: float | None       # the last prompt's time (live while busy); None before any
    idle_seconds: float | None         # since the last answer; None while busy or before one
    context_tokens: int | None         # None until the model has been called
    context_length: int
    estimated: bool                    # tokens include a rough estimate of rows sent since the count
    latency: float | None              # mean seconds per model call
    velocity: float | None             # output tokens per second of model time
    cwd: str
    title: str = ""
    activity: str = ""                 # what the spinner says
    classic: bool = False
    prompting: bool = False            # a question or confirmation owns the composer: no key hints
    cache_hit: float | None = None     # percent of prompt tokens served from the provider's cache


def compact_duration(seconds: float) -> str:
    """`42s`, `3m`, `2h 5m`, `1.5d` (the status line's session clock)."""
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


def prompt_clock(seconds: float | None, live: bool, t: Strings) -> str:
    """`⏲ 12s` for the last prompt (`⏱` while it runs); seconds stay visible at every scale."""
    if seconds is None:
        return "⏲ 0s"
    days, rest = divmod(max(seconds, 0.0), 86400)
    hours, rest = divmod(rest, 3600)
    minutes, secs = int(rest // 60), int(rest % 60)
    if days:
        text = t("cli.shared.duration_dhm", days=int(days), hours=int(hours), minutes=minutes)
    elif hours:
        text = (t("cli.shared.duration_hms", hours=int(hours), minutes=minutes, seconds=secs) if secs
                else t("cli.shared.duration_hm", hours=int(hours), minutes=minutes))
    elif minutes:
        text = t("cli.shared.duration_ms", minutes=minutes, seconds=secs) if secs \
            else t("cli.shared.duration_m", minutes=minutes)
    else:
        text = t("cli.shared.duration_s", seconds=int(seconds))
    return f"{'⏱' if live else '⏲'} {text}"


def token_count(value: int) -> str:
    """`950`, `1.2K`, `15K`, `256K`, `1.5M`."""
    if abs(value) < 1000:
        return str(value)
    for threshold, suffix in ((1_000_000_000, "B"), (1_000_000, "M"), (1_000, "K")):
        if abs(value) >= threshold:
            scaled = abs(value) / threshold
            text = f"{scaled:.{2 if scaled < 10 else 1 if scaled < 100 else 0}f}"
            text = text.rstrip("0").rstrip(".") if "." in text else text
            return f"{'-' if value < 0 else ''}{text}{suffix}"
    return f"{value:,}"


def window(tokens: int) -> str:
    """A context window as `256K` / `1M` (one decimal when it is not round)."""
    for unit, div in (("M", 1_000_000), ("K", 1_000)):
        if tokens >= div:
            value = tokens / div
            return f"{round(value)}{unit}" if abs(value - round(value)) < 0.05 else f"{value:.1f}{unit}"
    return str(tokens)


def short_model(model: str) -> str:
    name = model.split("/")[-1].removesuffix(".gguf")
    return f"{name[:23]}..." if len(name) > 26 else name


def _percent(snap: Snapshot) -> int | None:
    if snap.context_tokens is None or not snap.context_length:
        return None
    return max(0, min(100, round(min(snap.context_tokens, snap.context_length) / snap.context_length * 100)))


def _gauge_style(percent: int | None) -> str:
    if percent is None:
        return _DIM
    if percent >= 95:
        return "class:status-bar-critical"
    if percent > 80:
        return "class:status-bar-bad"
    return "class:status-bar-warn" if percent >= 50 else "class:status-bar-good"


def _cache_style(percent: float) -> str:
    """Higher is better, the opposite of the context gauge."""
    return "class:status-bar-good" if percent >= 70 else "class:status-bar-warn" if percent >= 40 else \
        "class:status-bar-bad"


def segments(snap: Snapshot, t: Strings) -> list[Fragments]:
    """The status line's fields for the width tier (<52, <76, wide), in their fixed order."""
    segs: list[Fragments] = [[(_SB, " ☤ "), (_STRONG, short_model(snap.model))]]
    narrow, wide = snap.width < 52, snap.width >= 76
    duration = compact_duration(snap.session_seconds)
    if narrow:
        return [*segs, [(_DIM, duration)]]
    percent = _percent(snap)
    mark = "~" if snap.estimated else ""
    label = f"{mark}{percent}%" if percent is not None else "--"
    if wide:
        context = (f"{mark}{token_count(min(snap.context_tokens, snap.context_length))}/{window(snap.context_length)}"
                   if snap.context_tokens is not None else t("cli.status_bar.ctx_unknown"))
        segs.append([(_DIM, context)])
        style = _gauge_style(percent)
        filled = round((percent or 0) / 100 * 10)
        segs.append([(style, f"[{'█' * filled}{'░' * (10 - filled)}]"), (_DIM, " "), (style, label)])
        if snap.latency is not None:
            segs.append([(_DIM, "◷ " + t("cli.status_bar.latency_label", value=f"{snap.latency:.1f}"))])
        if snap.velocity is not None:
            segs.append([(_DIM, "↑ " + t("cli.status_bar.velocity_label", value=f"{snap.velocity:.0f}"))])
    else:
        segs.append([(_gauge_style(percent), label)])
    if snap.cache_hit is not None:   # `main` puts the cache's share after the gauge, before the timings
        segs.insert(3 if wide else 2, [(_cache_style(snap.cache_hit), f"◎ {snap.cache_hit:.{1 if wide else 0}f}%")])
    segs.append([(_DIM, duration)])
    if wide:
        segs.append([(_DIM, prompt_clock(snap.prompt_seconds, snap.busy, t))])
        if snap.idle_seconds is not None and not snap.busy:
            segs.append([(_DIM, f"✓ {compact_duration(snap.idle_seconds)}")])
    return segs


def _hints(snap: Snapshot, t: Strings) -> list[tuple[str, str]]:
    if snap.prompting:
        return []
    if snap.busy:
        enter = snap.busy_mode if snap.busy_mode in ("steer", "queue") else "interrupt"
        pairs = [("enter", t(f"cli.modern.hint_{enter}"))]
        if enter != "queue":
            pairs.append(("tab", t("cli.modern.hint_queue")))
        return [*pairs, ("ctrl+c", t("cli.modern.hint_stop"))]
    return [("/", t("cli.modern.hint_commands")), ("@", t("cli.modern.hint_files")), ("!", t("cli.modern.hint_shell"))]


def _used(frags: Fragments) -> int:
    return sum(cells(text) for _, text in frags)


def trim(text: str, room: int) -> str:
    """*text* cut to one row of *room* cells, ending in `...` when cut."""
    if cells(text) <= room:
        return text
    if room <= 3:
        return "..."[:max(room, 0)]
    out, used = [], 0
    for ch in text:
        if used + cells(ch) + 3 > room:
            break
        out.append(ch)
        used += cells(ch)
    return "".join(out).rstrip() + "..."


def _fit(frags: Fragments, room: int) -> Fragments:
    if _used(frags) <= room:
        return frags
    return [(f"fg:{'#8B8682'}", trim("".join(text for _, text in frags), room))]


def cwd_label(cwd: str) -> str:
    home = os.path.expanduser("~")
    return "~" + cwd[len(home):] if cwd == home or cwd.startswith(home + os.sep) else cwd


def status_line(snap: Snapshot, t: Strings) -> Fragments:
    """The glyph layout's footer: fields, then the cwd when there is room, then live key hints."""
    left: Fragments = []
    for seg in segments(snap, t):
        if left:
            left.append((_DIM, " · "))
        left += seg
    right: Fragments = []
    for key, text in _hints(snap, t) if snap.width >= 76 else []:
        if right:
            right.append((_DIM, " · "))
        right += [(_STRONG, key), (_DIM, f" {text}")]
    used_left, used_right = _used(left), _used(right)
    room = snap.width - used_left - used_right - 6
    if room >= 12:
        cwd = cwd_label(snap.cwd)
        cwd = cwd if len(cwd) <= room else "…" + cwd[-(room - 1):]
        left += [(_DIM, " · "), (_DIM, cwd)]
        used_left += 3 + cells(cwd)
    if right and used_left + used_right + 2 > snap.width:
        right, used_right = [], 0
    pad: Fragments = [("", " " * max(1, snap.width - used_left - used_right - 1))] if right else []
    frags = _fit(left + pad + right + ([("", " ")] if right else []), snap.width)
    return [(f"{style} bg:default".strip(), text) for style, text in frags]


def status_bar(snap: Snapshot, t: Strings) -> Fragments:
    """The classic layout's bar above the composer: `│`-separated fields, the title pinned right."""
    sep = " · " if snap.width < 76 else " │ "
    frags: Fragments = []
    for seg in segments(snap, t):
        if frags:
            frags.append((_DIM, sep))
        frags += seg
    frags.append((_SB, " "))
    title = snap.title.strip()
    if title and snap.width >= 24:
        badge = f" {trim(title, max(6, min(30, snap.width // 3)) - 2)} "
        left = max(0, snap.width - cells(" ─") - cells(badge))
        kept: Fragments = []
        used = 0
        for style, text in frags:
            if used >= left:
                break
            text = text if used + cells(text) <= left else trim(text, left - used)
            kept.append((style, text))
            used += cells(text)
        frags = [*kept, (_DIM, " " * max(0, left - used)), (_DIM, " ─"), ("class:status-bar-session-title", badge)]
    if _used(frags) > snap.width:
        return [(_SB, trim("".join(text for _, text in frags), snap.width))]
    return frags


def top_rule(snap: Snapshot, now: float, accent: str, label: str) -> Fragments:
    """`── ⠹ Working… · 14s ───────── title ─`: live status on the left while busy, the title right."""
    left: Fragments = []
    if snap.busy:
        frame = SPIN[int(now * 10) % len(SPIN)]
        left = [(_RULE, "── "), (f"fg:{accent} bold", frame + " "), ("", snap.activity)]
        if snap.prompt_seconds is not None:
            left.append((f"{_DIM} bg:default", f" · {compact_duration(snap.prompt_seconds)}"))
        left.append((_RULE, " "))
    right: Fragments = [(_RULE, " "), (f"fg:{label}", snap.title), (_RULE, " ─")] if snap.title else []
    used = _used(left + right)
    if used >= snap.width:
        right, used = [], _used(left)
    return _fit([*left, (_RULE, "─" * max(0, snap.width - used)), *right], snap.width)


_QUEUE_ROWS = 3


def queue_dock(queued: list[str], width: int, rows: int, t: Strings) -> Fragments:
    """The prompts waiting for the next turn, above the composer: a heading, then the first few."""
    if not queued:
        return []
    shown = min(len(queued), _QUEUE_ROWS if rows >= 24 else 1)
    heading = t("cli.subagents.queue_heading", count=len(queued), controls=t("cli.subagents.controls_collapse"))
    lines = [f" {heading}", *(f" {n}. {' '.join(text.split())}" for n, text in enumerate(queued[:shown], 1))]
    if len(queued) > shown:
        lines.append("  " + t("cli.subagents.more_queued", count=len(queued) - shown))
    return [(_DIM, "\n".join(trim(line, width) for line in lines))]


def placeholder(busy: bool, mode: str, example: str, t: Strings, classic: bool) -> str:
    """The composer's grey text: an example prompt when idle, what Enter does while a turn runs."""
    if busy:
        return t("cli.tui.placeholder_busy") if classic else t(f"cli.modern.placeholder_busy_{mode}")
    return example


def prompt_styles(skin: Skin) -> dict[str, str]:
    """The prompt_toolkit classes the panels use, from the skin's colors as `main` maps them."""
    title, text = skin.color("banner_title", "#FFD700"), skin.color("banner_text", "#FFF8DC")
    dim, rule = skin.color("banner_dim", "#555555"), skin.color("input_rule", "#CD7F32")
    warn, error = skin.color("ui_warn", "#FF8C00"), skin.color("ui_error", "#FF6B6B")
    return {
        "hint": f"{dim} italic", "placeholder": f"{dim} italic", "prompt-working": f"{dim} italic",
        "clarify-border": rule, "clarify-title": f"{title} bold", "clarify-question": f"{text} bold",
        "clarify-choice": dim, "clarify-selected": f"{title} bold", "clarify-active-other": f"{title} italic",
        "clarify-answer": "#98FB98", "clarify-countdown": rule,
        "sudo-prompt": f"{error} bold", "sudo-border": rule, "sudo-title": f"{error} bold", "sudo-text": text,
        "approval-border": rule, "approval-title": f"{warn} bold", "approval-desc": f"{text} bold",
        "approval-cmd": f"{dim} italic", "approval-choice": dim, "approval-selected": f"{title} bold",
    }
