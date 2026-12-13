"""The shared-metrics question a profile that never answered is asked once, before its first
interactive chat, as `main` asks it: a full-screen radio list ("Help improve Hermes?", "Share with
Nous" / "No thanks", No thanks highlighted so Enter never opts anyone in), then one line saying
what was recorded.

The answer is two keys in the profile's config.yaml, `telemetry.shared_metrics.enabled` and
`.send`, both on or both off, plus `offer_version`. A profile counts as answered once either key
is written; a "No thanks" written before offer version 2 may never have been seen (an Enter typed
during start-up could answer it), so it is asked once more with the reason. Escape on a first
question leaves it unanswered (asked again next time); on that second asking it keeps "No thanks".

This build collects and sends no metrics: recording the user's answer is the whole feature here.
"""

import contextlib
import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from hermes.core.home import Home

OFFER_VERSION = 2
TITLE = "Help improve Hermes?"
CHOICES = (("Share with Nous", True), ("No thanks", False))   # (label, opted in)
NO_THANKS = 1
DOCS_URL = "https://hermes-agent.nousresearch.com/docs/developer-guide/relay-shared-metrics"
DESCRIPTION = (
    "Shared metrics are bounded counters: activity, outcomes, error classes (with a",
    "fixed-list reason when a memory write, compression, update or install fails),",
    "model routes, token totals, feature use, which settings differ from their defaults",
    "(by name; an on/off setting's name shows which way it is set, and one left at a",
    "value an older Hermes shipped is marked as such) and coarse machine facts. Never",
    "prompts, files, paths, error text or other setting values. Sharing sends them to",
    "Nous once a day. Apart from a one-time install note,",
    "data from before you opt in is never sent.",
    f"Details: {DOCS_URL}",
    "Change it any time: hermes setup telemetry",
)
REASK = "Asking once more: an earlier version could save \"No thanks\" before you saw this question."
HINT = "  ↑↓ navigate  ENTER/SPACE select  ESC cancel"
_SECTION = ("telemetry", "shared_metrics")


@dataclass(frozen=True, slots=True)
class Standing:
    """The profile's answer as its raw config.yaml holds it (defaults are not an answer)."""

    decided: bool
    reask: bool

    @classmethod
    def of(cls, raw: Mapping[str, Any]) -> Standing:
        telemetry = raw.get("telemetry")
        section = telemetry.get("shared_metrics") if isinstance(telemetry, Mapping) else None
        section = section if isinstance(section, Mapping) else {}
        answered = "enabled" in section or "send" in section
        reask = answered and section.get("enabled") is not True and section.get("offer_version") != OFFER_VERSION
        return cls(answered and not reask, reask)


def should_offer(home: Home, environ: Mapping[str, str], *, query: str | None, ignore_user_config: bool) -> bool:
    """A person at a terminal, starting an interactive chat whose config can be saved."""
    from hermes.cli.install import managed_system

    if query or ignore_user_config:
        return False
    if environ.get("HERMES_DESKTOP") or _on(environ.get("HERMES_NONINTERACTIVE", "")):
        return False
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return False
    return managed_system(home, environ) is None


def offer_before_chat(home: Home, environ: Mapping[str, str], *, query: str | None, ignore_user_config: bool) -> None:
    """Ask the question when this profile has not answered it; record and report the answer. Both chat surfaces
    ask before they start (`main`: `hermes_cli/main.py` `offer_consent_before_chat`, before the REPL or the TUI)."""
    from hermes.core.config.store import ConfigStore, Unreadable

    if not should_offer(home, environ, query=query, ignore_user_config=ignore_user_config):
        return
    store = ConfigStore(home.path)
    try:
        standing = Standing.of(store.user())
    except (Unreadable, OSError, ValueError):
        return
    if standing.decided:
        return
    try:
        picked = ask(reask=standing.reask)
    except (KeyboardInterrupt, EOFError):
        print()
        return
    if picked is None and not standing.reask:
        _say("  Not answered; Hermes will ask again. Decide any time with `hermes setup telemetry`.", "2")
        return
    opted_in = picked is not None and CHOICES[picked][1]
    record(store, opted_in)
    if picked is None:
        _say("  Kept \"No thanks\". Change it any time with `hermes setup telemetry`.", "2")
    else:
        outcome = "sent to Nous once a day" if opted_in else "off"
        _say(f"✓ Shared metrics {outcome}. Change it any time with `hermes setup telemetry`.", "32")


def record(store: Any, opted_in: bool) -> None:
    """Both opt-ins and the offer version, in one write of config.yaml (only these keys change)."""

    def change(doc: Any) -> None:
        doc.set((*_SECTION, "enabled"), opted_in)
        doc.set((*_SECTION, "send"), opted_in)
        doc.set((*_SECTION, "offer_version"), OFFER_VERSION)

    store.update(change)


def ask(*, reask: bool) -> int | None:
    """The index chosen in the full-screen list, or None when it was left (Esc, q, Ctrl+D, Ctrl+C)."""
    import curses
    import termios

    description = (REASK, *DESCRIPTION) if reask else DESCRIPTION
    _flush()   # an Enter typed while Hermes started must not answer a question never seen
    chosen: list[int | None] = [None]

    def run(screen: Any) -> None:
        _colors(curses)
        cursor = NO_THANKS
        while True:
            _draw(curses, screen, description, cursor)
            action = _action(curses, screen, screen.getch())
            if action in ("up", "down"):
                cursor = (cursor + (1 if action == "down" else -1)) % len(CHOICES)
            elif action == "select":
                chosen[0] = cursor
                return
            elif action == "cancel":
                return

    try:
        curses.wrapper(run)
    except termios.error:
        return None
    _flush()
    return chosen[0]


def _colors(curses: Any) -> None:
    curses.curs_set(0)
    if curses.has_colors():
        curses.start_color()
        curses.use_default_colors()
        curses.init_pair(1, curses.COLOR_GREEN, -1)
        curses.init_pair(2, curses.COLOR_YELLOW, -1)


def _put(curses: Any, screen: Any, y: int, x: int, text: str, width: int, attr: int) -> None:
    with contextlib.suppress(curses.error):   # past the screen's edge
        screen.addnstr(y, x, text, width, attr)


def _draw(curses: Any, screen: Any, description: tuple[str, ...], cursor: int) -> None:
    """Title on the top row, the description (cut to leave room for the choices), the key hint,
    a blank row, then one row per choice: an arrow at the cursor, a filled radio at the default."""
    screen.clear()
    rows, columns = screen.getmaxyx()
    room = max(0, rows - 4 - min(len(CHOICES), 5))
    shown = list(description[:room])
    if len(description) > room and shown:
        shown[-1] = f"  ... {len(description) - room + 1} more description lines (enlarge terminal)"
    for row, line in enumerate(shown, start=1):
        _put(curses, screen, row, 0, line, columns - 1, curses.A_NORMAL)
    colored = curses.has_colors()
    _put(curses, screen, 0, 0, TITLE, columns - 1, curses.A_BOLD | (curses.color_pair(2) if colored else 0))
    _put(curses, screen, len(shown) + 1, 0, HINT, columns - 1, curses.A_DIM)
    top = len(shown) + 3
    for index, (label, _) in enumerate(CHOICES):
        if top + index >= rows - 1:
            break
        attr = curses.A_BOLD | (curses.color_pair(1) if colored else 0) if index == cursor else curses.A_NORMAL
        prefix = f" {'→' if index == cursor else ' '} ({'●' if index == NO_THANKS else '○'}) "
        _put(curses, screen, top + index, 0, prefix, columns - 1, attr)
        _put(curses, screen, top + index, len(prefix), label, max(0, columns - 1 - len(prefix)), attr)
    screen.refresh()


def _action(curses: Any, screen: Any, key: int) -> str:
    keys = {curses.KEY_UP: "up", ord("k"): "up", curses.KEY_DOWN: "down", ord("j"): "down",
            curses.KEY_ENTER: "select", 10: "select", 13: "select", ord(" "): "select",
            ord("q"): "cancel", 3: "cancel", 4: "cancel"}
    if key != 27:
        return keys.get(key, "")
    screen.timeout(60)   # an arrow's bytes can arrive in separate reads: wait briefly for the rest
    try:
        follow = screen.getch()
        if follow == -1:
            return "cancel"
        if follow in (ord("["), ord("O")):
            return {ord("A"): "up", ord("B"): "down"}.get(screen.getch(), "")
        return ""
    finally:
        screen.timeout(-1)


def _flush() -> None:
    import termios

    try:
        if sys.stdin.isatty():
            termios.tcflush(sys.stdin, termios.TCIFLUSH)
    except (OSError, termios.error):
        pass


def _say(text: str, sgr: str) -> None:
    color = sys.stdout.isatty() and os.environ.get("NO_COLOR") is None and os.environ.get("TERM") != "dumb"
    print(f"\x1b[{sgr}m{text}\x1b[0m" if color else text, flush=True)


def _on(value: str) -> bool:
    return value.strip().lower() in {"1", "true", "yes", "on"}


__all__ = ["OFFER_VERSION", "Standing", "ask", "offer_before_chat", "record", "should_offer"]
