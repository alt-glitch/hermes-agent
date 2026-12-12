"""Voice replies across real gateway admissions, app restarts and scripted local providers."""

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path

from tests.integration.test_gateway_reactions import Agent

from hermes.core.home import Home
from hermes.core.media_delivery import Policy
from hermes.gateway.delivery.voice import ChatVoice, TurnSpeech, speech
from hermes.gateway.delivery.writes import Lane
from hermes.gateway.platforms.loopback import LoopbackAdapter
from hermes.gateway.process.assembly import start, stop
from hermes.gateway.types import (
    ChatRef,
    ChatType,
    Inbound,
    MediaKind,
    MediaRef,
    Outbound,
    ReplyTarget,
    Sender,
    ids,
)
from hermes.rpc.types import Message, MessageId, ToolCallId, ToolCallPart, ToolResultPart


def chat(chat_id: str = "42", platform: str = "loopback") -> ChatRef:
    return ChatRef(platform, ids.chat_id(chat_id), ChatType.DM)


def test_legacy_opt_out_survives_restart_and_concurrent_changes(tmp_path: Path) -> None:
    config = {"voice": {"auto_tts": True}}
    default = ChatVoice.of(Home.at(tmp_path), {}, config)
    work = ChatVoice.of(Home.at(tmp_path / "profiles/work"), {}, config)
    room = chat("!group:example.com", "matrix")
    old = {"42": "off", "43": "all", room.chat_id: "off", "work:future-platform:12": "voice_only"}
    default.path.write_text(json.dumps(old))
    assert default.mode(chat()) == "off" and default.mode(room) == "off"
    assert work.mode(chat()) == "all" and work.mode(room) == "all"
    assert ChatVoice.of(default.home, {}, {}).mode(chat("43")) == "off"

    # Two gateway processes saving the same chat under different bots must keep both updates.
    with ThreadPoolExecutor(max_workers=2) as pool:
        on = pool.submit(default.command, chat(), "on")
        off = pool.submit(work.command, chat(), "off")
        assert "Voice mode enabled." in on.result()
        assert "Voice mode disabled." in off.result()
    assert json.loads(default.path.read_text()) == old | {"loopback:42": "voice_only", "work:loopback:42": "off"}
    assert ChatVoice.of(default.home, {}, config).mode(chat()) == "voice_only"
    assert ChatVoice.of(work.home, {}, config).mode(chat()) == "off"
    assert default.mode(chat("42", "telegram")) == "off"


def test_partial_preferences_fail_closed_and_recover(tmp_path: Path) -> None:
    voice = ChatVoice.of(Home.at(tmp_path), {}, {"voice": {"auto_tts": True}})
    partial = '{"loopback:42":"off"'
    for broken in (partial, "[]"):
        voice.path.write_text(broken)
        assert voice.mode(chat()) == "off"
        assert "Could not" in voice.command(chat(), "tts")
        assert voice.path.read_text() == broken
    voice.path.write_text(partial + "}")
    assert "Voice mode enabled." in voice.command(chat(), "")
    assert "voice reply to voice messages" in voice.command(chat(), "status")
    assert "Voice mode disabled." in voice.command(chat(), "")
    assert voice.mode(chat()) == "off"


def test_routed_synthesis_and_local_sessions(tmp_path: Path) -> None:
    async def scenario() -> None:
        owner = ChatVoice.of(Home.at(tmp_path), {}, {"voice": {"auto_tts": True}})
        routed = Home.at(tmp_path / "profiles/coder")
        routed.path.mkdir(parents=True)
        (routed.path / "config.yaml").write_text(
            "tts:\n  provider: local-test\n  providers:\n    local-test:\n"
            "      command: cp {input_path} {output_path}\n"
        )
        clips: list[str] = []

        def collect(_op: str, out: Outbound) -> None:
            assert out.file and out.file.kind == MediaKind.VOICE
            clips.append(Path(out.file.path).read_text())

        lane = Lane(LoopbackAdapter(fate=collect))
        for platform in ("local", "a2a", "loopback"):
            target = ReplyTarget(chat(platform=platform))
            await owner.deliver(partial(speech, routed, {}), lane, target, "1", f"**{platform}**", voice_input=True)
        assert clips == ["loopback"]
        assert not list((routed.path / "cache/voice").iterdir())

    asyncio.run(scenario())


def test_voice_commands_voice_notes_and_typed_turns_across_restart(tmp_path: Path) -> None:
    """Real session and media pipeline, audio only on a voice note until /voice tts."""
    config = ("stt:\n  provider: local-test\n  providers:\n    local-test:\n      command: echo spoken\n"
              "tts:\n  provider: local-test\n  providers:\n    local-test:\n"
              "      command: cp {input_path} {output_path}\n")
    (tmp_path / "config.yaml").write_text(config)
    env = {"LOOPBACK_ALLOW_ALL_USERS": "true", "HERMES_GATEWAY_LOCK_DIR": str(tmp_path / "locks")}
    async def scenario(*, restarted: bool) -> None:
        sent: asyncio.Queue[tuple[str | None, str]] = asyncio.Queue()

        def collect(_op: str, out: Outbound) -> None:
            if out.file:
                assert out.file.kind == MediaKind.VOICE
                sent.put_nowait((out.target.reply_to, Path(out.file.path).read_text()))
            else:
                sent.put_nowait((None, out.text))

        async def expect(text: str, *, voice_to: str | None = None) -> None:
            reply_to, shown = await asyncio.wait_for(sent.get(), 10)
            assert reply_to == voice_to
            assert shown == text if text == "ok" else shown.startswith(text)

        adapter = LoopbackAdapter(fate=collect)
        engine = Agent(tmp_path)
        running = await start(Home.at(tmp_path), env, {"loopback": {"home_channel": "c0"}},
                              {"loopback": {}}, engine=engine, adapters={"loopback": adapter})

        def send(message: str, text: str, *media: MediaRef) -> None:
            adapter.deliver(Inbound(chat(), Sender(ids.user_id("u")), ids.platform_message_id(message), text,
                                    0.0, media=media))

        try:
            if not restarted:
                send("on", "/voice on")
                await expect("Voice mode enabled.")
                send("first", "typed text")
                await expect("ok")
                adapter.blobs["note"] = b"OggS...."
                send("second", "", MediaRef(MediaKind.VOICE, "note", "audio/ogg"))
                await expect("ok")
                await expect("ok", voice_to="second")
                send("tts", "/voice tts")
                await expect("Auto-TTS enabled.")
                return
            send("status", "/voice status")
            await expect("Voice mode: TTS")
            send("third", "typed after restart")
            await expect("ok")
            await expect("ok", voice_to="third")
            send("off", "/voice off")
            await expect("Voice mode disabled.")
            send("fourth", "typed again")
            await expect("ok")
            send("check", "/voice status")
            await expect("Voice mode: Off")
            assert sent.empty()
        finally:
            await stop(running)
            running.runtime.app.services.live.join(timeout=5)
            engine.db.close()

    asyncio.run(scenario(restarted=False))
    asyncio.run(scenario(restarted=True))


def test_only_the_matching_speech_call_can_supply_audio(tmp_path: Path) -> None:
    home = Home.at(tmp_path)
    clip = home.mkdir("cache", "audio") / "note.ogg"
    clip.write_bytes(b"OggS")
    log = clip.with_name("log.ogg")
    log.write_bytes(b"unrelated tool output")
    speech = TurnSpeech(voice_input=True)
    calls = (
        ToolCallPart(call=ToolCallId("a"), name="tool_call",
                     arguments=json.dumps({"calls": [{"name": "session_search", "arguments": {}}]})),
        ToolCallPart(call=ToolCallId("b"), name="tool_call",
                     arguments=json.dumps({"calls": json.dumps([{"name": "text_to_speech", "arguments": {}}])})),
        ToolCallPart(call=ToolCallId("c"), name="text_to_speech", arguments="{}"),
    )
    speech.observe(Message(id=MessageId("calls"), role="assistant", parts=calls, created_at=0))
    assert speech.calls == {"b", "c"}
    tag = f"[[audio_as_voice]]\nMEDIA:{clip}"
    for call, contents in (("a", f"MEDIA:{log}"), ("b", json.dumps({"success": True, "media_tag": tag})),
                           ("c", tag), ("missing", f"MEDIA:{log}")):
        part = ToolResultPart(call=ToolCallId(call), name="tool_call", content=contents)
        speech.observe(Message(id=MessageId(call), role="tool", parts=(part,), created_at=0))
    files = speech.attachments(home, Policy(strict=True))
    assert [(file.path, file.kind) for file in files] == [(clip, MediaKind.VOICE)]
    speech.sent.add(clip)
    assert not speech.attachments(home, Policy(strict=True))


def test_failed_or_invalid_tool_results_cannot_send_an_attachment(tmp_path: Path) -> None:
    home = Home.at(tmp_path)
    secret = home.path / ".env"
    secret.write_text("LOCAL_TEST=true")
    clip = home.mkdir("cache", "audio") / "failed.ogg"
    clip.write_bytes(b"OggS")
    speech = TurnSpeech(voice_input=False, calls={"tts"})
    for error, content in ((True, f"MEDIA:{clip}"), (False, f"MEDIA:{secret}"),
                           (False, json.dumps({"success": False, "media_tag": f"MEDIA:{clip}"}))):
        part = ToolResultPart(call=ToolCallId("tts"), name="text_to_speech", content=content, is_error=error)
        speech.observe(Message(id=MessageId("tool"), role="tool", parts=(part,), created_at=0))
    assert not speech.attachments(home, Policy())
