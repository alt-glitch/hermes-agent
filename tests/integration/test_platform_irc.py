"""IRC through the real gateway process against a local IRC server (`irc_standin.py`).

What an IRC user sees: the bot registers (taking `nick_` when its nick is taken), answers PING and
joins the channel; a private message is answered privately, one PRIVMSG per line with Markdown
reduced to plain text; in the channel only a line addressed `nick: ...` is answered, in the channel,
and the agent receives it without the address; other channel chatter is left alone.
"""
from __future__ import annotations

import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from irc_standin import StandIn
from platform_world import World, log_says, user_texts

pytestmark = pytest.mark.platforms("posix")


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    world = World(tmp_path)
    yield world
    world.close()


def test_private_and_addressed_channel_lines_are_answered(world: World) -> None:
    standin = StandIn(taken=("hermes",))
    world.closers.append(standin.close)
    home, log = world.gateway(
        [{"text": "**Sure.**\n\nSee [the docs](https://d.io)\n\n`ok`"}, {"text": "in the channel"}], config="",
        env={"IRC_SERVER": "127.0.0.1", "IRC_PORT": str(standin.port), "IRC_USE_TLS": "false",
             "IRC_NICKNAME": "hermes", "IRC_CHANNEL": "#lab", "IRC_ALLOWED_USERS": "alice",
             "IRC_HOME_CHANNEL": "#lab"}, strip=("IRC_",))
    log_says(home, "irc connected as hermes_")
    lines = standin.lines()
    assert "NICK hermes_" in lines and "PONG :keepalive" in lines and "JOIN #lab" in lines
    standin.says("alice", "hermes_", "help me")
    standin.wait(lambda: len(standin.privmsgs()) >= 3)
    assert standin.privmsgs()[:3] == ["PRIVMSG alice :Sure.", "PRIVMSG alice :See the docs (https://d.io)",
                                      "PRIVMSG alice :ok"]
    standin.says("alice", "#lab", "just chatting")
    standin.says("alice", "#lab", "hermes_: what now?")
    standin.wait(lambda: len(standin.privmsgs()) >= 4)
    time.sleep(1.0)
    assert standin.privmsgs()[3:] == ["PRIVMSG #lab :in the channel"]
    assert user_texts(log) == ["help me", "what now?"]
