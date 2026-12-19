"""What a chat command sends its chat after its reply (`hermes.gateway.delivery.feed.Later`), over the real gateway
runtime and the loopback platform: an agent's answer produced outside a turn goes out as `main`'s background
delivery sends it (gateway/run_background.py: the header and the text left once its `MEDIA:` lines are taken out,
else the empty words when there is no file either, then each file), and a file goes out as a document with its
caption (`main`'s `/save` export: `send_document(..., caption=...)`)."""

import asyncio
from pathlib import Path

from tests.integration.test_gateway_reactions import Agent
from tests.integration.waiting import until_async

from hermes.core.home import Home
from hermes.core.ids import SessionId
from hermes.gateway.delivery.feed import Later
from hermes.gateway.platforms.loopback import LoopbackAdapter
from hermes.gateway.process.assembly import start, stop
from hermes.gateway.types import ChatRef, ChatType, MediaKind, Outbound, ReplyTarget


def _sent(tmp_path: Path, act: str) -> list[Outbound]:
    """Each write the chat got after the command's deliverer did *act* (`result:<text>` or `file`)."""

    async def scenario() -> list[Outbound]:
        writes: list[Outbound] = []
        adapter = LoopbackAdapter(bot="bot", fate=lambda op, out: writes.append(out) if op == "send" else None)
        engine = Agent(tmp_path)
        running = await start(Home.at(tmp_path), {"LOOPBACK_ALLOW_ALL_USERS": "true",
                                                  "HERMES_GATEWAY_LOCK_DIR": str(tmp_path / "locks")},
                              {"loopback": {"home_channel": "c0"}}, {"loopback": {}}, engine=engine,
                              adapters={"loopback": adapter})
        try:
            runtime = running.runtime
            await until_async(lambda: runtime.platforms["loopback"].identity is not None)
            feed = runtime.feed(SessionId("s-later"))
            later = Later(asyncio.get_running_loop(), feed, ReplyTarget(ChatRef("loopback", "c1", ChatType.DM)))
            done = feed.pushed + 1
            if act == "file":
                later.file(tmp_path / "export.md", "Session export: export.md")
            else:
                later.result("✅ Background task complete\n", act.removeprefix("result:"), "(No response generated)")
            await until_async(lambda: feed.handled >= done)
            return writes
        finally:
            await stop(running)
            running.runtime.app.services.live.join(timeout=5)
            engine.db.close()

    (tmp_path / "chart.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\0" * 64)
    (tmp_path / "export.md").write_text("# exported\n")
    return asyncio.run(scenario())


def _shown(writes: list[Outbound]) -> list[tuple[str, str | None, str | None]]:
    return [(out.text, out.file.kind.value if out.file else None, Path(out.file.path).name if out.file else None)
            for out in writes]


def test_an_answer_with_a_file_sends_its_words_then_the_file(tmp_path: Path) -> None:
    writes = _sent(tmp_path, f"result:Here is the chart.\nMEDIA:{tmp_path / 'chart.png'}")
    assert _shown(writes) == [("✅ Background task complete\nHere is the chart.", None, None),
                              ("", MediaKind.IMAGE.value, "chart.png")]


def test_an_answer_that_is_only_a_file_sends_the_file_alone(tmp_path: Path) -> None:
    writes = _sent(tmp_path, f"result:MEDIA:{tmp_path / 'chart.png'}")
    assert _shown(writes) == [("", MediaKind.IMAGE.value, "chart.png")]


def test_an_empty_answer_says_so(tmp_path: Path) -> None:
    assert _shown(_sent(tmp_path, "result:")) == [("✅ Background task complete\n(No response generated)", None, None)]


def test_a_file_goes_as_a_document_with_its_caption(tmp_path: Path) -> None:
    writes = _sent(tmp_path, "file")
    assert _shown(writes) == [("", MediaKind.DOCUMENT.value, "export.md")]
    assert writes[0].file is not None and writes[0].file.caption == "Session export: export.md"
