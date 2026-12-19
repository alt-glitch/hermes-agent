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
from hermes.gateway.delivery.feed import Later, Say
from hermes.gateway.platforms.loopback import LoopbackAdapter
from hermes.gateway.process.assembly import start, stop
from hermes.gateway.types import ChatRef, ChatType, Inbound, MediaKind, Outbound, ReplyTarget, Sender, SendResult
from hermes.rpc import events as ev
from hermes.rpc.types import NoticeId


def _sent(tmp_path: Path, act: str) -> list[Outbound]:
    """Each write the chat got after the command's deliverer did *act* (`result:<text>`, `file`, or `early`: a line
    given before the command's own reply is said, then the reply)."""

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
            if act == "early":   # a fast /btw answer: ready while the command's reply is still being said
                await asyncio.to_thread(later.line, "💬 /btw: the answer")   # from the command's thread, as in use
                feed.push(Say(later.target, "💬 Thinking about it on the side..."))
                done = feed.pushed + 1
                later.replied()
                await until_async(lambda: feed.handled >= done)
                return writes
            later.replied()   # the command's own reply is out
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


def test_a_line_ready_before_the_commands_reply_follows_it(tmp_path: Path) -> None:
    """`main` answers the command first and sends what it finishes as a later message (`/btw`'s ack, then its
    answer), however fast the answer is."""
    assert [text for text, _, _ in _shown(_sent(tmp_path, "early"))] == [
        "💬 Thinking about it on the side...", "💬 /btw: the answer"]


def test_a_review_that_ends_before_the_commands_reply_follows_it(tmp_path: Path) -> None:
    """`/refine` starts the background review inside the command; when the review's "💾 Self-improvement review"
    line comes before the command's reply is said, the chat still sees the reply first (`main`: the started line,
    then the review's result)."""

    async def scenario() -> list[str]:
        adapter = LoopbackAdapter(bot="bot")
        engine = Agent(tmp_path)
        running = await start(Home.at(tmp_path), {"LOOPBACK_ALLOW_ALL_USERS": "true",
                                                  "HERMES_GATEWAY_LOCK_DIR": str(tmp_path / "locks")},
                              {"loopback": {"home_channel": "c0"}}, {"loopback": {}}, engine=engine,
                              adapters={"loopback": adapter})
        try:
            runtime = running.runtime
            await until_async(lambda: runtime.platforms["loopback"].identity is not None)
            chat = ChatRef("loopback", "c1", ChatType.DM)
            adapter.deliver(Inbound(chat=chat, sender=Sender(id="u"), message_id="m1", text="hello", at=0.0))
            await until_async(lambda: "ok" in adapter.chat.texts("c1"))   # a turn: the chat its notices go to
            (feed,) = [feed for feed in runtime.feeds.values() if feed.last is not None]
            await until_async(lambda: not feed.turns and feed.handled >= feed.pushed)   # the turn is over
            later = Later(asyncio.get_running_loop(), feed, ReplyTarget(chat))   # the command is being answered
            feed.push(ev.Notice(id=NoticeId("n1"), level="info", text="💾 Self-improvement review: saved a note"))
            feed.push(Say(later.target, "⚗ Reviewing this conversation in the background..."))
            done = feed.pushed + 1
            later.replied()
            await until_async(lambda: feed.handled >= done)
            return adapter.chat.texts("c1")
        finally:
            await stop(running)
            running.runtime.app.services.live.join(timeout=5)
            engine.db.close()

    assert asyncio.run(scenario())[-2:] == ["⚗ Reviewing this conversation in the background...",
                                           "💾 Self-improvement review: saved a note"]


def _retried(tmp_path: Path, *, rewrite: bool, words: str = "") -> tuple[list[bytes], list[str]]:
    """A reply's `MEDIA:` file whose first send is refused (a platform hiccup), rewritten meanwhile when *rewrite*:
    the bytes each attempt that reached the platform read, and the chat's texts. With *words* the reply says them
    first, and the file is rewritten while they are sent (after the reply was read, before the file goes)."""
    chart = tmp_path / "chart.png"
    received: list[bytes] = []
    said: list[str] = []

    class Flaky(LoopbackAdapter):
        async def send(self, out: Outbound) -> SendResult:
            if out.file is None:
                said.append(out.text)
                if words and out.text == words:
                    await asyncio.to_thread(chart.write_bytes, b"\x89PNG\r\n\x1a\n" + b"swapped" * 8)
                return await super().send(out)
            if words:
                received.append(await asyncio.to_thread(Path(out.file.path).read_bytes))
                return await super().send(out)
            received.append(await asyncio.to_thread(Path(out.file.path).read_bytes))
            if len(received) == 1:
                if rewrite:   # another writer, after the check
                    await asyncio.to_thread(chart.write_bytes, b"\x89PNG\r\n\x1a\n" + b"swapped" * 8)
                return SendResult.refused("hiccup")
            return await super().send(out)

    async def scenario() -> None:
        adapter = Flaky(bot="bot")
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
            later.replied()   # the command's own reply is out
            done = feed.pushed + 1
            later.result("", f"{words}\nMEDIA:{chart}" if words else f"MEDIA:{chart}", "")
            await until_async(lambda: feed.handled >= done, timeout=60)
        finally:
            await stop(running)
            running.runtime.app.services.live.join(timeout=5)
            engine.db.close()

    chart.write_bytes(ORIGINAL)
    asyncio.run(scenario())
    return received, said


ORIGINAL = b"\x89PNG\r\n\x1a\n" + b"checked" * 8


def test_a_refused_file_is_sent_again_as_it_was_checked(tmp_path: Path) -> None:
    assert _retried(tmp_path, rewrite=False) == ([ORIGINAL, ORIGINAL], [])


def test_a_file_rewritten_after_the_reply_named_it_is_not_sent(tmp_path: Path) -> None:
    """The check is taken when the delivery policy accepts the reply's tag, not when the file's turn to go comes."""
    assert _retried(tmp_path, rewrite=False, words="Here it is.") == (
        [], ["Here it is.", "⚠️ Couldn't deliver the image attachment."])


def test_a_file_rewritten_after_it_was_checked_is_not_sent(tmp_path: Path) -> None:
    """Harness item 65: the file a reply named is sent as it was when it was checked or not at all; `main` reopens
    the path on each attempt and sends whatever is there by then."""
    assert _retried(tmp_path, rewrite=True) == ([ORIGINAL], ["⚠️ Couldn't deliver the image attachment."])
