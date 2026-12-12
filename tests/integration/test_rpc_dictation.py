"""Live and uploaded dictation share a filter. A controlled peer exercises all three streaming formats."""

import base64
import json
from pathlib import Path
from typing import Any

import pytest
from tests.integration.test_rpc_settings import Client
from websockets.sync import client as sockets

from hermes.core.home import Home
from hermes.rpc import assembly
from hermes.rpc.handlers.dictation import control
from hermes.rpc.server import Call, Connection, Fail
from hermes.rpc.voice_types import DictationControl


class Peer:
    """Protocol-level responses, including interim revisions and deliberate refusal."""

    def __init__(self, provider: str) -> None:
        self.provider = provider
        self.received: list[bytes] = []
        self.responses: list[dict[str, Any]] = []
        self.closed = False
        self.refuse = False
        if provider == "xai":
            self.responses.append({"type": "transcript.created"})

    def connect(self, address: str, **kwargs: Any) -> Peer:
        self.closed = False
        headers = kwargs["additional_headers"]
        if self.provider == "openai":
            assert address == "wss://api.openai.com/v1/realtime?intent=transcription"
            assert headers == {"Authorization": "Bearer secret-openai"}
        elif self.provider == "xai":
            assert address.startswith("wss://api.x.ai/v1/stt?")
            assert "interim_results=true" in address
            assert headers == {"Authorization": "Bearer secret-xai"}
        else:
            assert address.startswith("wss://api.elevenlabs.io/v1/speech-to-text/realtime?")
            assert "language_code=fr" in address
            assert headers == {"xi-api-key": "secret-elevenlabs"}
        return self

    def send(self, message: bytes | str) -> None:
        if self.refuse:
            self.responses.append({"type": "error", "error": "secret message"})
            return
        if isinstance(message, bytes):
            assert self.provider == "xai"
            self.received.append(message)
            self.responses.append({"type": "transcript.partial", "text": "Turn"})
            return
        frame = json.loads(message)
        kind = frame.get("type")
        if kind == "session.update":
            audio = frame["session"]["audio"]["input"]
            assert audio["format"]["rate"] == 24000
            assert audio["transcription"] == {"model": "gpt-live-transcribe", "languages": ["fr"]}
        elif kind == "input_audio_buffer.append":
            self.received.append(base64.b64decode(frame["audio"]))
            self.responses.append({"type": "conversation.item.input_audio_transcription.delta", "delta": "Turn"})
        elif kind == "input_audio_buffer.commit":
            self.responses.append({"type": "conversation.item.input_audio_transcription.completed",
                                   "transcript": "Turn it on."})
        elif kind == "audio.done":
            self.responses.extend([{"type": "transcript.partial", "is_final": True, "text": "Turn it"},
                                   {"type": "transcript.partial", "speech_final": True, "text": "Turn it on."},
                                   {"type": "transcript.done"}])
        elif frame["commit"]:
            assert frame["audio_base_64"] == ""
            self.responses.append({"message_type": "committed_transcript", "text": "Turn it on."})
        else:
            self.received.append(base64.b64decode(frame["audio_base_64"]))
            self.responses.append({"message_type": "partial_transcript", "text": "Turn"})

    def recv(self, timeout: float) -> str:
        if not self.responses:
            raise TimeoutError
        return json.dumps(self.responses.pop(0))

    def close(self) -> None:
        self.closed = True


@pytest.mark.parametrize("provider", ["openai", "xai", "elevenlabs"])
def test_partials_are_replaced_at_commit_and_disconnect_releases_the_stream(
    provider: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    (tmp_path / "config.yaml").write_text(f"stt:\n  provider: {provider}\n  streaming: true\n  language: fr\n")
    (tmp_path / ".env").write_text("VOICE_TOOLS_OPENAI_KEY=secret-openai\nXAI_API_KEY=secret-xai\n"
                                   "ELEVENLABS_API_KEY=secret-elevenlabs\n")
    peer = Peer(provider)
    monkeypatch.setattr(sockets, "connect", peer.connect)
    app = assembly.start(Home.at(tmp_path))
    first = Call(Connection(send=lambda _: None), app.services)
    second = Call(Connection(send=lambda _: None), app.services)
    try:
        status = control(first, DictationControl())
        assert not status.token and status.provider == provider
        assert status.sample_rate == (24000 if provider == "openai" else 16000)
        start = control(first, DictationControl(action="start"))
        samples = b"\x01\x00" * start.frame_length
        feed = DictationControl(action="feed", token=start.token, pcm=base64.b64encode(samples).decode())
        with pytest.raises(Fail, match="no longer active"):
            control(second, feed)
        with pytest.raises(Fail, match="mono"):
            control(first, DictationControl(action="feed", token=start.token, pcm="YQ=="))
        partial = control(first, feed)
        assert not partial.final and partial.transcript == "Turn" and peer.received == [samples]
        end = DictationControl(action="end", token=start.token)
        result = control(first, end)
        assert result.final and result.transcript == "Turn it on." and peer.closed
        with pytest.raises(Fail, match="no longer active"):
            control(first, end)

        peer = Peer(provider)
        monkeypatch.setattr(sockets, "connect", peer.connect)
        retry = control(first, DictationControl(action="start"))
        assert retry.token != start.token
        app.dispatcher.closed(first.connection)
        assert peer.closed

        peer = Peer(provider)
        monkeypatch.setattr(sockets, "connect", peer.connect)
        last = control(second, DictationControl(action="start"))
        peer.refuse = True
        with pytest.raises(Fail, match="interrupted") as failure:
            control(second, DictationControl(action="feed", token=last.token, pcm=feed.pcm))
        assert "secret" not in str(failure.value) and peer.closed
    finally:
        app.close()


def test_no_live_stream_without_explicit_setting_and_direct_credentials(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("TOOL_GATEWAY_USER_TOKEN=private\n")
    client = Client(tmp_path)
    try:
        assert not client.ok("voice.stream", {"action": "start"})["token"]
        for provider in ("nous", "command", "groq", "local"):
            client.ok("config.set", {"changes": {"stt.streaming": True, "stt.provider": provider}})
            assert not client.ok("voice.stream")["provider"]
        assert client.fails("voice.stream", {"action": "end", "token": "unknown"}) == "conflict"
    finally:
        client.close()


def test_voice_stream_stdio_and_live_socket_commit_final_only(tmp_path: Path) -> None:
    """The real transport, with a loopback provider that acknowledges the last incomplete PCM frame."""
    from threading import Event, Thread

    from websockets.sync.server import ServerConnection, serve

    sent = Event()

    def peer(socket: ServerConnection) -> None:
        assert socket.request is not None and socket.request.headers["Authorization"] == "Bearer local-dictation"
        assert json.loads(socket.recv(timeout=3))["type"] == "session.update"
        frame = json.loads(socket.recv(timeout=3))
        assert frame["type"] == "input_audio_buffer.append" and len(base64.b64decode(frame["audio"])) == 4800
        socket.send(json.dumps({"type": "conversation.item.input_audio_transcription.delta", "delta": "blue"}))
        sent.set()
        for message in socket:
            frame = json.loads(message)
            if frame["type"] == "input_audio_buffer.commit":
                socket.send(json.dumps({"type": "conversation.item.input_audio_transcription.completed",
                                        "transcript": "blue sky"}))
                return
            assert base64.b64decode(frame["audio"]) == b"\x01\x00"

    with serve(peer, "127.0.0.1", 0) as server:
        thread = Thread(target=server.serve_forever)
        thread.start()
        port = server.socket.getsockname()[1]
        (tmp_path / "config.yaml").write_text("stt:\n  provider: openai\n  streaming: true\n  openai:\n"
                                              f"    base_url: http://127.0.0.1:{port}/v1\n"
                                              "    api_key: local-dictation\n")
        client = Client(tmp_path)
        try:
            status = client.ok("voice.stream")
            assert status["sample_rate"] == 24000 and status["frame_length"] == 2400
            token = client.ok("voice.stream", {"action": "start"})["token"]
            frame = base64.b64encode(b"\1\0" * 2400).decode()
            first = client.ok("voice.stream", {"action": "feed", "token": token, "pcm": frame})
            assert sent.wait(timeout=3)
            partial = first
            for _ in range(10):
                if partial["transcript"]:
                    break
                partial = client.ok("voice.stream", {"action": "feed", "token": token, "pcm": "AQA="})
            assert not partial["final"] and partial["transcript"] == "blue"
            final = client.ok("voice.stream", {"action": "end", "token": token})
            assert final["final"] and final["transcript"] == "blue sky"
        finally:
            server.shutdown()
            thread.join(timeout=5)
            client.close()


def test_whisper_model_is_reused_then_released_on_idle_profile_change_and_disconnect(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sys
    from threading import Event
    from types import SimpleNamespace
    from weakref import finalize

    from hermes.rpc import methods as m
    from hermes.rpc.handlers import capabilities
    from hermes.tools.media.stt import HomeSpeech
    from hermes.tools.registry.types import NoProvisioner

    loaded: list[str] = []
    released: list[Event] = []

    class Packages(NoProvisioner):
        def available(self, name: str) -> bool:
            return name == "stt-whisper"

    class Model:
        def __init__(self, model: str, **kwargs: Any) -> None:
            assert kwargs["local_files_only"]
            loaded.append(model)
            released.append(Event())
            finalize(self, released[-1].set)

        def transcribe(self, file: str, **kwargs: Any) -> Any:
            return [SimpleNamespace(text="transcribed locally")], None

    monkeypatch.setitem(sys.modules, "faster_whisper", SimpleNamespace(WhisperModel=Model))
    monkeypatch.setattr(capabilities, "_speech", lambda home: HomeSpeech.of(home, {}, Packages()))
    config = tmp_path / "config.yaml"
    local = "stt:\n  provider: local\n  local:\n    model: tiny\n"
    config.write_text(local + "    unload_after_idle_seconds: 1\n")
    app = assembly.start(Home.at(tmp_path))
    first = Call(Connection(send=lambda _: None), app.services)
    second = Call(Connection(send=lambda _: None), app.services)
    audio = m.Transcribe(audio="AQA=", mime="audio/wav")
    try:
        for _ in range(2):
            assert capabilities.voice_transcribe(first, audio).text == "transcribed locally"
        assert loaded == ["tiny"]
        assert released[0].wait(timeout=4)
        config.write_text(local)
        capabilities.voice_transcribe(first, audio)
        capabilities.voice_transcribe(second, audio)
        assert loaded == ["tiny"] * 3
        assert not released[1].is_set() and not released[2].is_set()
        app.dispatcher.closed(first.connection)
        assert released[1].wait(timeout=2)
        assert not released[2].is_set()
        config.write_text("stt:\n  enabled: false\n")
        with pytest.raises(Fail, match="disabled"):
            capabilities.voice_transcribe(second, audio)
        assert released[2].wait(timeout=2)
    finally:
        app.dispatcher.closed(second.connection)
        app.close()
