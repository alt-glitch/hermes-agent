"""`hermes insights [--days N] [--source S]` and the terminal's `/insights [N | --days N] [--source S]`."""

from __future__ import annotations

import re
import sqlite3
import time
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Protocol

from hermes.services.insights import history, render, report
from hermes.services.insights.pricing import PriceBook

if TYPE_CHECKING:
    from pathlib import Path

    from hermes.core.home import Home
    from hermes.core.i18n import Strings
    from hermes.slash import Call, Reply


class Invocation(Protocol):
    @property
    def home(self) -> Home: ...
    @property
    def environ(self) -> Mapping[str, str]: ...
    @property
    def args(self) -> Any: ...


def generate(home: Path, days: int, source: str | None, *, now: float | None = None) -> report.Report | None:
    """The report over the last *days* days of *home*'s `state.db`, or None when it has none yet.
    Raises `sqlite3.Error` or `StoreError` when the database cannot be read."""
    from hermes.store.sessions import open_state_reader

    db = open_state_reader(home)
    if db is None:
        return None
    window = history.Window((time.time() if now is None else now) - days * 86400, source)
    try:
        found = db.read(lambda conn: history.read(conn, window))
    finally:
        db.close()
    return report.build(found, days, source, PriceBook(home))


def _strings(home: Path, environ: Mapping[str, str]) -> Strings:
    from hermes.core.config.layers import effective
    from hermes.core.config.store import ConfigStore, Unreadable
    from hermes.core.i18n import Strings

    try:
        config = ConfigStore(home).load(lookup=environ.get).data
    except (Unreadable, OSError, ValueError):
        config = effective({}, lookup=environ.get)
    return Strings.for_profile(home, config, environ)


def _terminal_text(home: Path, days: int, source: str | None, t: Strings) -> str:
    """What the terminal prints; a database that cannot be read is one error line, as in `main`."""
    from hermes.store import StoreError

    try:
        found = generate(home, days, source)
    except (sqlite3.Error, StoreError) as error:
        return t("gateway.insights.error", error=str(error))
    if found is None:
        return f"  {t('cli.insights.no_session_data')}"
    return render.terminal(found)


def insights_command(ctx: Invocation) -> int:
    """`hermes insights`."""
    home = ctx.home.path
    print(_terminal_text(home, int(ctx.args.days), ctx.args.source, _strings(home, ctx.environ)))
    return 0


_DASHED = re.compile("[\u2012\u2013\u2014\u2015](days|source)")


def parse_args(text: str) -> tuple[int, str | None] | str:
    """`N`, `--days N`, `--source S` in any order (a phone's em dash for `--` too): (days, source),
    or the bad `--days` value."""
    parts = _DASHED.sub(r"--\1", text).split()
    days, source, i = 30, None, 0
    while i < len(parts):
        word, value = parts[i], parts[i + 1] if i + 1 < len(parts) else None
        if word == "--days" and value is not None:
            try:
                days = int(value)
            except ValueError:
                return value
            i += 2
        elif word == "--source" and value is not None:
            source, i = value, i + 2
        else:
            days = int(word) if word.isdecimal() else days
            i += 1
    return days, source


def slash_insights(call: Call) -> Reply:
    """`/insights` in the terminal: the same page `hermes insights` prints."""
    from hermes.slash import Reply

    t = call.host.strings
    parsed = parse_args(call.args)
    if isinstance(parsed, str):
        return Reply.say(f"  {t('gateway.insights.invalid_days', value=parsed)}")
    return Reply.say(*_terminal_text(call.host.home.path, *parsed, t).split("\n"))
