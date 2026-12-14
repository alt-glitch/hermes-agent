"""What a Discord user sees, against `main`.

Session keys: `main`'s own adapter (discord.py 2.7.1, installed for `main`'s interpreter under
`_refs/tmp/platforms/discord/site`) is pointed at the stand-in (`discord.http.Route.BASE` and
`DiscordWebSocket.DEFAULT_GATEWAY`, which discord.py dials before asking REST) and fed every chat
kind; the rewrite's adapter reads the same events, and the two must admit the same messages under
the same session keys.

Rendering: `main` sent a reply as `format_message(reply)` (`convert_table_to_bullets`: pipe tables
as bullet groups; Discord renders the rest of the Markdown itself). The rewrite's `render` must give
the same text for every reply in the corpus and for generated tables, except `INTENDED`, where
`main` took a fence line for a table row and lost the fence (reproduced here).

`main` runs in its own interpreter (`HERMES_BASELINE`), once per batch.
"""

import asyncio
import importlib.util
import json
import os
import random
import shlex
import subprocess
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import pytest
from baseline import requires_baseline, run_baseline

from hermes.gateway import KeyPolicy, session_key
from hermes.gateway.platforms.discord.format import render
from hermes.gateway.types import Inbound

if TYPE_CHECKING:
    from hermes.core.home import Home

CORPUS: dict[str, str] = {
    "plain": "Sure! I've set a reminder for 5 p.m. tomorrow.",
    "markdown": "**Berlin, today**\n\n- 🌤️ Partly cloudy\n- 💨 Wind 12 km/h\n\n> quoted\n\n`code` and ~~strike~~",
    "fence": "```python\ndef add(a, b):\n    return a + b  # | not | a | table\n```",
    "simple_table": "| Name | Age |\n|---|---|\n| Alice | 30 |\n| Bob | 25 |",
    "aligned": "| Tool | Speed | Cost |\n|:-----|:-----:|-----:|\n| hermes | fast | $0 |\n| other | slow | $9 |",
    "row_labels": "| | Q1 | Q2 |\n|---|---|---|\n| Revenue | 10 | 12 |\n| Cost | 4 | 5 |",
    "label_column": "| Metric | Value |\n|---|---|\n| Latency | 12 ms | extra |",
    "empty_cells": "| a | b | c |\n|---|---|---|\n|  | 2 |  |\n| 1 |  | 3 |",
    "no_outer_pipes": "a | b\n--- | ---\n1 | 2\n3 | 4",
    "inline_code_pipe": "| cmd | what |\n|---|---|\n| `ls | grep x` | filters |\n| `a|b` | pipe |",
    "escaped_pipe": "| expr | meaning |\n|---|---|\n| a \\| b | or |",
    "apostrophes": "| who | says |\n|---|---|\n| don`t | it`s |",
    "cjk": "| 名前 | 年齢 |\n|---|---|\n| 太郎 | 30 |",
    "table_in_fence": "```\n| a | b |\n|---|---|\n| 1 | 2 |\n```\n\n| x | y |\n|---|---|\n| 3 | 4 |",
    "text_around": "Here are the results:\n\n| Model | Score |\n|---|---|\n| A | 0.9 |\n\nLet me know!",
    "one_column": "| only |\n|---|\n| row |",
    "header_only": "| a | b |\n|---|---|",
    "bold_cells": "| **key** | _value_ |\n|---|---|\n| **x** | *y* |",
    "links": "| site | link |\n|---|---|\n| docs | [here](https://example.com/a|b) |",
    "two_tables": "| a | b |\n|---|---|\n| 1 | 2 |\n\ntext\n\n| c | d |\n|---|---|\n| 3 | 4 |",
}
INTENDED = {"fence_after_table": "| a | b |\n|---|---|\n```|\n|---|---|\n```"}

_CODE = r"""
import json, sys
from gateway.platforms.helpers import convert_table_to_bullets
print(json.dumps([convert_table_to_bullets(text) for text in json.load(sys.stdin)]))
"""


def _generated(count: int) -> list[str]:
    rng = random.Random(11)
    cell = ["x", "", "`a | b`", "a \\| b", "**b**", "don`t", "it`s", "😀", "1.5", "`", "``x``", "name"]
    out = []
    for _ in range(count):
        width = rng.randint(1, 4)
        rows = [" | ".join(rng.choice(cell) for _ in range(width + rng.choice([0, 0, 1, -1])))
                for _ in range(rng.randint(1, 5))]
        edge = rng.choice(["|", ""])
        lines = [f"{edge} {' | '.join(f'h{i}' for i in range(width))} {edge}", "|" + "|".join(["---"] * width) + "|"]
        lines += [f"{edge} {row} {edge}" for row in rows]
        out.append(rng.choice(["", "intro\n\n"]) + "\n".join(lines) + rng.choice(["", "\n\nafter"]))
    return out


@requires_baseline
def test_rendered_text_matches_main() -> None:
    inputs = list(CORPUS.values()) + _generated(400)
    expected = run_baseline(_CODE, inputs)
    differ = [(text, want, render(text)) for text, want in zip(inputs, expected, strict=True) if render(text) != want]
    assert not differ, differ[:3]


@requires_baseline
def test_the_intended_difference_is_mains_lost_fence() -> None:
    [shown] = run_baseline(_CODE, list(INTENDED.values()))
    assert "|---|---|" not in shown            # `main` regrouped the fenced lines as table rows
    assert "```|\n|---|---|\n```" in render(INTENDED["fence_after_table"])


# --- session keys: `main`'s own adapter and the rewrite's, against the same stand-in -----------------

_MAIN_ADAPTER = r"""
import asyncio, json, os, sys
sys.path.insert(0, os.environ["DISCORD_SITE"])
import discord.gateway, discord.http, yarl
discord.http.Route.BASE = os.environ["DISCORD_API"]
discord.gateway.DiscordWebSocket.DEFAULT_GATEWAY = yarl.URL(os.environ["DISCORD_WS"])  # never the real Discord
from gateway.config import PlatformConfig
from gateway.session import build_session_key
from plugins.platforms.discord.adapter import DiscordAdapter

async def main():
    adapter = DiscordAdapter(PlatformConfig(enabled=True, token=os.environ["DISCORD_TOKEN"],
                                            extra={"slash_commands": False}))
    seen = []
    async def capture(event):
        s = event.source
        seen.append({"id": event.message_id, "text": event.text, "source": s.to_dict(),
                     "keys": [build_session_key(s, g, t) for g, t in ((True, False), (False, False), (True, True))]})
    adapter.handle_message = capture
    print(json.dumps({"connected": await adapter.connect()}), flush=True)
    await asyncio.to_thread(sys.stdin.readline)
    await asyncio.sleep(1.5)
    print(json.dumps({"events": seen}), flush=True)
    await adapter.disconnect()
asyncio.run(main())
"""
_spec = importlib.util.spec_from_file_location(
    "discord_standin_diff", Path(__file__).resolve().parents[1] / "integration" / "discord_standin.py")
assert _spec is not None and _spec.loader is not None
_STANDIN: Any = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_STANDIN)
# discord.py 2.7.1, which `main` installs on demand, as `uv pip install --target` left it on the work machine.
SITE = "/home/dev/workspaces/_refs/tmp/platforms/discord/site"
GATES = {"DISCORD_ALLOWED_USERS": "111,222", "DISCORD_HISTORY_BACKFILL": "false", "DISCORD_COMMAND_SYNC_POLICY": "off",
         "HERMES_DISCORD_TEXT_BATCH_DELAY_SECONDS": "0", "DISCORD_FREE_RESPONSE_CHANNELS": "701"}


def _script(standin: Any) -> list[str]:
    """Every chat kind a Discord user writes in, as `user_says` calls; returns the message ids."""
    alice, bob, bot, other_bot = _STANDIN.ALICE, _STANDIN.BOB, _STANDIN.BOT, _STANDIN.OTHER_BOT
    chat, general, old_thread = _STANDIN.CHAT, _STANDIN.GENERAL, _STANDIN.OLD_THREAD

    ids = [standin.user_says("hello in a DM")]
    ids.append(standin.user_says("talking among ourselves", channel=general))
    opened = standin.user_says(f"<@{bot['id']}> plan the launch", channel=general, mentions=[bot])
    ids.append(opened)
    time.sleep(1.0)   # the thread opens before anyone writes in it
    ids.append(standin.user_says("and the budget?", channel=opened, author=bob))
    ids.append(standin.user_says(f"<@!{bot['id']}> in an old thread", channel=old_thread, mentions=[bot]))
    ids.append(standin.user_says("old thread, no mention", channel=old_thread))
    ids.append(standin.user_says("free channel", channel=chat, author=bob))
    ids.append(standin.user_says(f"<@{bot['id']}> about that", channel=general, kind=19, reply_to=ids[1],
                                 mentions=[bot]))
    ids.append(standin.user_says(f"<@{alice['id']}> look", channel=general, author=bob, mentions=[alice]))
    ids.append(standin.user_says(f"<@{bot['id']}> from a bot", channel=general, author=other_bot, mentions=[bot]))
    return ids


@requires_baseline
@pytest.mark.skipif(not Path(SITE).is_dir(), reason=f"needs discord.py 2.7.1 installed at {SITE}")
def test_session_keys_match_mains_own_adapter(tmp_path: Path) -> None:
    """`main`'s DiscordAdapter (discord.py 2.7.1 from `SITE`) and the rewrite's read the same events
    from the stand-in; for each message both admit or both drop it, and the session keys (default,
    shared groups, per-user threads), chat ids, types, names and topics are the same."""
    standin = _STANDIN.StandIn("main-token")
    try:
        main_events, ids = _run_main(standin, tmp_path)
        ours = asyncio.run(_run_ours(standin, tmp_path, ids))
    finally:
        standin.close()
    theirs = {e["id"]: e for e in main_events}
    assert set(theirs) == set(ours), (sorted(theirs), sorted(ours))
    assert len(theirs) == 7   # 3 of the 10 are dropped by both: no mention, mentions another, a bot
    for message_id, (inbound, keys) in ours.items():
        source = theirs[message_id]["source"]
        assert keys == theirs[message_id]["keys"], (message_id, source)
        assert (inbound.chat.chat_id, inbound.chat.chat_type.value, inbound.chat.thread_id, inbound.chat.name,
                inbound.chat.topic, inbound.chat.scope_id, inbound.sender.id, inbound.sender.name) == (
            source["chat_id"], source["chat_type"], source["thread_id"], source["chat_name"],
            source["chat_topic"], source.get("guild_id"), source["user_id"], source["user_name"]), source
        assert inbound.text == theirs[message_id]["text"]


def _run_main(standin: Any, tmp: Path) -> tuple[list[dict[str, Any]], list[str]]:
    prefix = shlex.split(os.environ["HERMES_BASELINE"])
    env = {k: v for k, v in os.environ.items() if not k.startswith(("DISCORD_", "HERMES_"))} | GATES | {
        "HERMES_BASELINE": os.environ["HERMES_BASELINE"], "BENCH_HOME": str(tmp / "main-home"),
        "HERMES_HOME": str(tmp / "main-home"), "HERMES_GATEWAY_LOCK_DIR": str(tmp / "main-locks"),
        "DISCORD_SITE": SITE, "DISCORD_API": standin.api, "DISCORD_WS": standin.ws_url, "DISCORD_TOKEN": "main-token"}
    proc = subprocess.Popen([*prefix, "-c", _MAIN_ADAPTER], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, env=env)
    assert proc.stdout is not None and proc.stdin is not None
    try:
        line = proc.stdout.readline()
        if not json.loads(line or "{}").get("connected"):
            proc.kill()
            raise AssertionError(proc.stderr.read() if proc.stderr else line)
        ids = _script(standin)
        proc.stdin.write("done\n")
        proc.stdin.flush()
        events = json.loads(proc.stdout.readline())["events"]
    finally:
        proc.wait(timeout=60)
    return events, ids


async def _run_ours(standin: Any, tmp: Path, ids: list[str]) -> dict[str, tuple[Inbound, list[str]]]:
    from hermes.gateway.config import PlatformSettings
    from hermes.gateway.platforms.discord import create

    home = tmp / "home"
    home.mkdir()
    from hermes.core.secret import Secret

    adapter = create(PlatformSettings(name="discord", token=Secret("main-token"), extra={"api_url": standin.api},
                                      secrets=GATES), cast("Home", _Home(home)))
    await adapter.connect()
    seen: dict[str, Inbound] = {}

    async def sink(inbound: Inbound) -> None:
        seen[inbound.message_id] = inbound

    listening = asyncio.create_task(adapter.listen(sink))
    for message_id in ids:   # Discord delivers the same messages to the new connection
        standin.dispatch("MESSAGE_CREATE", standin.find(message_id))
        if message_id == ids[2]:
            await asyncio.sleep(0.5)   # the auto-thread's first write, then follow-ups in it
            await adapter.typing(seen[message_id].chat)
    await asyncio.sleep(1.0)
    await adapter.close()
    await listening
    policies = (KeyPolicy(), KeyPolicy(group_per_user=False), KeyPolicy(thread_per_user=True))
    return {mid: (inbound, [session_key(inbound.chat, inbound.sender, p, "default") for p in policies])
            for mid, inbound in seen.items()}


class _Home:
    """The one thing the adapter reads from a profile home: its directory."""

    def __init__(self, path: Path) -> None:
        self.path = path
