"""One-off sends (`hermes.gateway.outbound.send`) to what only this tree has: a plugin's platform, a left-out
platform. The Telegram rows are proven against `main` in tests/differential/test_gateway_outbound_vs_main.py."""

import asyncio
import json
from pathlib import Path

from tests.integration.test_gateway_reactions import Agent
from tests.integration.test_plugins_platform_enabled import ADAPTER, MANIFEST
from tests.integration.waiting import until_async

from hermes.core.home import Home
from hermes.gateway import directory, outbound
from hermes.gateway.platforms.loopback import LoopbackAdapter
from hermes.gateway.process.assembly import start, stop
from hermes.gateway.types import ChatRef, ChatType, Inbound, Sender


def _plugin_home(tmp_path: Path) -> Home:
    root = tmp_path / "home"
    plugin = root / "plugins" / "pushy"
    plugin.mkdir(parents=True)
    (plugin / "plugin.toml").write_text(MANIFEST.format(api="1.6", enabled="paired"))
    (plugin / "adapter.py").write_text(ADAPTER)
    (root / "config.yaml").write_text("plugins:\n  enabled: [pushy]\n")
    return Home.at(root)


def test_a_plugin_platform_is_built_with_its_plugin_loaded(tmp_path: Path) -> None:
    """The plugin's factory runs while its plugin is open (its data folder is usable), with the profile's
    settings, and what it refuses with is the answer."""
    home = _plugin_home(tmp_path)
    environ = {"PUSHY_RELAY_URL": "https://relay.example"}
    sent = asyncio.run(outbound.send(home, environ, "pushy", "hi"))   # its home channel: the plugin's constant
    assert sent == outbound.Refused("plugin pushy could not start Pushy: Fatal: stand-in: the adapter's setup was "
                                    "recorded")
    assert json.loads((home.path / "plugin-data" / "pushy" / "made.json").read_text())["home"] == "device"
    named = asyncio.run(outbound.send(home, environ, "pushy:phone-1", "hi"))   # no target syntax: a name
    assert named == outbound.Refused("Could not resolve 'phone-1' on pushy. The plugin parser did not recognize it "
                                     "and no channel-directory entry matched.")


def test_a_left_out_platform_says_so_plainly(tmp_path: Path) -> None:
    """SPEC-v1 section 6 item 9: a platform this version does not ship is named as such; nothing is sent."""
    root = tmp_path / "home"
    root.mkdir()
    (root / "config.yaml").write_text("platforms:\n  feishu:\n    enabled: true\n")
    sent = asyncio.run(outbound.send(Home.at(root), {}, "feishu:oc_1", "hi"))
    assert isinstance(sent, outbound.Refused)
    assert sent.error.startswith("Feishu / Lark is not available in this version of Hermes")
    assert (root / "config.yaml").read_text() == "platforms:\n  feishu:\n    enabled: true\n"


def test_the_gateway_lists_the_chats_it_has_talked_with(tmp_path: Path) -> None:
    """`main`'s channel directory: when a platform connects, the chats its conversations were with are written to
    `channel_directory.json` (most recently active first, a chat with a topic as `<chat>:<topic>`), with the
    person's aliases over them; a one-off send then finds a chat by its name."""
    root = tmp_path / "home"
    root.mkdir()
    (root / directory.ALIASES).write_text(json.dumps({"loopback": {"c2": "Team room"}}))
    environ = {"LOOPBACK_ALLOW_ALL_USERS": "true", "HERMES_GATEWAY_LOCK_DIR": str(tmp_path / "locks")}

    async def run(chats: list[tuple[ChatRef, str]]) -> None:
        adapter = LoopbackAdapter(bot="bot")
        engine = Agent(root)
        running = await start(Home.at(root), environ, {"loopback": {"home_channel": "c0"}}, {"loopback": {}},
                              engine=engine, adapters={"loopback": adapter})
        try:
            await until_async(lambda: running.runtime.platforms["loopback"].identity is not None)
            for n, (chat, text) in enumerate(chats):
                adapter.deliver(Inbound(chat=chat, sender=Sender(id="u", name="Alice"), message_id=f"m{n}", text=text,
                                        at=0.0))
                await until_async(lambda chat=chat: "ok" in adapter.chat.texts(chat.chat_id))
            await until_async(lambda: (root / directory.DIRECTORY).exists())
        finally:
            await stop(running)
            running.runtime.app.services.live.join(timeout=5)
            engine.db.close()

    # one gateway run each, so the first chat's turn has stored all it writes before the second begins
    asyncio.run(run([(ChatRef("loopback", "c1", ChatType.DM, name="Alice"), "hello")]))
    asyncio.run(run([(ChatRef("loopback", "c2", ChatType.GROUP, thread_id="t9", name="Team", topic="Deploys"),
                      "hi all")]))
    (root / directory.DIRECTORY).unlink()   # written at the first connect, before these chats
    asyncio.run(run([]))                     # the next start lists them
    written = json.loads((root / directory.DIRECTORY).read_text())
    listed = [(e["id"], e["name"], e["type"], e["thread_id"]) for e in written["platforms"]["loopback"]]
    assert listed == [("c2:t9", "Team / Deploys", "group", "t9"), ("c1", "Alice", "dm", None),
                      ("c2", "Team room", "dm", None)]   # most recently active first; an alias for a chat not listed
    #                                                      comes last, "dm" unless a WhatsApp group (main's rule)
    assert directory.resolve(root, "loopback", "alice") == "c1"
    assert directory.resolve(root, "loopback", "team room (dm)") == "c2"


def test_an_adapter_that_lists_its_channels_fills_the_directory(tmp_path: Path) -> None:
    """A platform whose adapter can list the chats it may post to (`ListsChannels`, `main`'s Discord and Slack
    builders) is listed from that, not from the chats seen; a server channel is named `#name` in `--list`."""

    class Listing(LoopbackAdapter):
        async def list_channels(self) -> list[directory.Listed]:
            return [directory.Listed("c7", "general", "channel", guild="Acme")]

    root = tmp_path / "home"
    root.mkdir()

    async def run() -> None:
        engine = Agent(root)
        running = await start(Home.at(root), {"LOOPBACK_ALLOW_ALL_USERS": "true",
                                               "HERMES_GATEWAY_LOCK_DIR": str(tmp_path / "locks")},
                              {"loopback": {}}, {"loopback": {}}, engine=engine,
                              adapters={"loopback": Listing(bot="b")})
        try:
            await until_async(lambda: (root / directory.DIRECTORY).exists())
        finally:
            await stop(running)
            running.runtime.app.services.live.join(timeout=5)
            engine.db.close()

    asyncio.run(run())
    written = json.loads((root / directory.DIRECTORY).read_text())
    assert written["platforms"] == {"loopback": [
        {"id": "c7", "name": "general", "type": "channel", "thread_id": None, "guild": "Acme"}]}
    assert directory.resolve(root, "loopback", "Acme/general") == "c7"
