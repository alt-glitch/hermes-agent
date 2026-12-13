"""`/insights [N | --days N] [--source S]`: the usage report over the profile's stored history.

The terminal prints the page `hermes insights` prints; a chat gets the shorter form (`render.chat`,
main's `format_gateway`), where a profile with no history yet reads as no sessions in the window.
"""

import sqlite3

from hermes.services.insights import generate, parse_args, render
from hermes.services.insights.report import Empty
from hermes.slash.registry import Surface
from hermes.slash.reply import Call, Host, Reply
from hermes.store import StoreError


def insights(call: Call[Host]) -> Reply:
    t, chat = call.host.strings, call.host.surface is Surface.GATEWAY
    parsed = parse_args(call.args)
    if isinstance(parsed, str):
        words = t("gateway.insights.invalid_days", value=parsed)
        return Reply.say(words if chat else f"  {words}")
    days, source = parsed
    try:
        found = generate(call.host.home.path, days, source)
    except (sqlite3.Error, StoreError) as error:
        return Reply.say(t("gateway.insights.error", error=str(error)))
    if chat:
        return Reply.say(*render.chat(found or Empty(days, source)).split("\n"))
    if found is None:
        return Reply.say(f"  {t('cli.insights.no_session_data')}")
    return Reply.say(*render.terminal(found).split("\n"))
