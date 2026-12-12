"""A profile handoff must not send a recording or return its words to the former owner."""

import base64
from collections.abc import Iterator
from pathlib import Path

import pytest
from tests.integration.test_rpc_dictation import Peer
from websockets.sync import client as sockets

from hermes.core.home import Home
from hermes.rpc import assembly, methods, voice_types
from hermes.rpc.handlers import capabilities, dictation, voice
from hermes.rpc.server import Call, Connection, Fail
from hermes.tools.media.stt import Transcript


@pytest.fixture
def call(tmp_path: Path) -> Iterator[Call[assembly.Services]]:
    (tmp_path / "config.yaml").write_text("stt:\n  provider: openai\n  streaming: true\n  language: fr\n")
    (tmp_path / ".env").write_text("VOICE_TOOLS_OPENAI_KEY=secret-openai\n")
    app = assembly.start(Home.at(tmp_path))
    connection = Connection(send=lambda _: None)
    try:
        yield Call(connection, app.services)
    finally:
        app.dispatcher.closed(connection)
        app.close()


def handoff(home: Path) -> None:
    folder = home / "profiles_run_elsewhere"
    folder.mkdir(exist_ok=True)
    (folder / "default.json").write_text("{}")


@pytest.mark.parametrize("when", ["before", "open", "before-feed", "feed", "end", "cancel-feed", "cancel-end"])
def test_live_transcription_fences_ownership_and_cancellation(
    call: Call[assembly.Services], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, when: str,
) -> None:
    peer = Peer("openai")
    opened: list[str] = []
    closed: list[str] = []

    def connect(address: str, **kwargs: object) -> Peer:
        opened.append(address)
        if when == "open":
            handoff(tmp_path)
        return peer.connect(address, **kwargs)

    monkeypatch.setattr(sockets, "connect", connect)
    monkeypatch.setattr(peer, "close", lambda: closed.append("closed"))
    start = voice_types.DictationControl(action="start")
    if when == "before":
        handoff(tmp_path)
    if when in ("before", "open"):
        sent: list[bytes | str] = []
        monkeypatch.setattr(peer, "send", sent.append)
        with pytest.raises(Fail) as error:
            dictation.control(call, start)
        assert error.value.kind == "conflict"
        assert len(opened) == len(closed) == int(when == "open")
        assert not sent
        assert call.connection.recording is None
        return
    token = dictation.control(call, start).token
    if when == "before-feed":
        handoff(tmp_path)
    send = peer.send

    def reply(message: bytes | str) -> None:
        send(message)
        if when.startswith("cancel-"):
            dictation.control(call, voice_types.DictationControl(action="cancel", token=token))
        else:
            handoff(tmp_path)

    monkeypatch.setattr(peer, "send", reply)
    action = "end" if when.endswith("end") else "feed"
    with pytest.raises(Fail) as error:
        dictation.control(call, voice_types.DictationControl(
            action=action, token=token, pcm=base64.b64encode(b"\x00\x00").decode()))
    assert error.value.kind == "conflict"
    assert call.connection.recording is None and closed == ["closed"]
    if when == "before-feed":
        assert not peer.received


@pytest.mark.parametrize("when", ["before", "during", "disconnect"])
def test_recording_upload_cannot_cross_handoff_or_disconnect(
    call: Call[assembly.Services], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, when: str,
) -> None:
    called: list[Path] = []

    def transcribe(path: Path, context: object) -> Transcript:
        called.append(path)
        if when == "disconnect":
            call.connection.closed = True
        else:
            handoff(tmp_path)
        return Transcript(True, "private transcript")

    monkeypatch.setattr(dictation, "transcribe", transcribe)
    if when == "before":
        handoff(tmp_path)
    params = methods.Transcribe(audio="YQ==", mime="audio/wav")
    with pytest.raises(Fail) as error:
        capabilities.voice_transcribe(call, params)
    assert error.value.kind == "conflict" and "private" not in str(error.value)
    assert len(called) == int(when != "before")
    assert all(not path.exists() for path in called)


@pytest.mark.platforms("posix")
def test_recording_cleanup_leaves_a_replacement_file_alone(
    call: Call[assembly.Services], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    replacement: list[Path] = []
    modes: list[int] = []

    def transcribe(path: Path, context: object) -> Transcript:
        modes.append(path.stat().st_mode & 0o777)
        path.rename(tmp_path / "moved")
        path.write_text("replacement")
        replacement.append(path)
        return Transcript(True, "done")

    monkeypatch.setattr(dictation, "transcribe", transcribe)
    params = methods.Transcribe(audio="YQ==", mime="audio/wav")
    capabilities.voice_transcribe(call, params)
    assert replacement[0].read_text() == "replacement"
    assert modes == [0o600]


def test_live_voice_status_refuses_a_handoff(call: Call[assembly.Services], tmp_path: Path) -> None:
    handoff(tmp_path)
    with pytest.raises(Fail) as error:
        voice.status(call, methods.Empty())
    assert error.value.kind == "conflict"


@pytest.mark.parametrize("when", ["before", "during"])
def test_a_live_voice_offer_belongs_to_the_requesting_profile(
    call: Call[assembly.Services], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, when: str,
) -> None:
    from hermes.tools.net import Http, Response

    sent: list[str] = []

    def post(http: Http, url: str, **kwargs: object) -> Response:
        sent.append(url)
        handoff(tmp_path)
        return Response(200, {}, b'{"transport":{"type":"webrtc","sdp":"v=0private"}}', url)

    monkeypatch.setattr(Http, "post", post)
    if when == "before":
        handoff(tmp_path)
    with pytest.raises(Fail) as error:
        voice.session(call, voice_types.LiveVoiceOffer(sdp="v=0"))
    assert error.value.kind == "conflict" and "private" not in str(error.value)
    assert len(sent) == int(when == "during")


@pytest.mark.parametrize("when", ["before", "open", "before-feed", "feed"])
def test_wake_detector_releases_its_owner_on_handoff(
    call: Call[assembly.Services], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, when: str,
) -> None:
    from hermes.rpc.handlers import wake

    (tmp_path / "config.yaml").write_text("wake_word:\n  enabled: true\n  capture: client\n")
    events: list[str] = []

    class Detector:
        frame_length = 1

        def __init__(self, *args: object) -> None:
            events.append("start")
            if when == "open":
                handoff(tmp_path)

        def feed(self, block: bytes) -> str:
            events.append("feed")
            handoff(tmp_path)
            return "private"

        def close(self) -> None:
            events.append("stop")

    monkeypatch.setattr(wake, "Listener", Detector)
    start = voice_types.WakeControl(action="start")
    if when == "before":
        handoff(tmp_path)
    if when in ("before", "open"):
        with pytest.raises(Fail) as error:
            wake.control(call, start)
        assert error.value.kind == "conflict"
        assert events == ([] if when == "before" else ["start", "stop"])
    else:
        active = wake.control(call, start)
        if when == "before-feed":
            handoff(tmp_path)
        with pytest.raises(Fail) as error:
            wake.control(call, voice_types.WakeControl(action="feed", token=active.token, pcm="AAA="))
        assert error.value.kind == "conflict"
        assert events == (["start", "stop"] if when == "before-feed" else ["start", "feed", "stop"])
    assert call.connection.wake is None


def test_wake_status_does_not_return_a_stale_claim(
    call: Call[assembly.Services], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from hermes.rpc.handlers import wake

    (tmp_path / "config.yaml").write_text("wake_word:\n  enabled: true\n  capture: client\n")
    closed: list[bool] = []

    class Detector:
        frame_length = 1

        def __init__(self, *args: object) -> None:
            pass

        def close(self) -> None:
            closed.append(True)

    monkeypatch.setattr(wake, "Listener", Detector)
    status = wake.control(call, voice_types.WakeControl(action="start"))
    assert status.token
    context = voice.context

    def revoke(home: Home) -> object:
        speech = context(home)
        handoff(tmp_path)
        return speech

    monkeypatch.setattr(voice, "context", revoke)
    with pytest.raises(Fail) as error:
        wake.control(call, voice_types.WakeControl())
    assert error.value.kind == "conflict"
    assert closed == [True] and call.connection.wake is None


def test_a_stream_status_after_handoff_retires_the_old_provider(
    call: Call[assembly.Services], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    peer = Peer("openai")
    monkeypatch.setattr(sockets, "connect", peer.connect)
    assert dictation.control(call, voice_types.DictationControl(action="start")).token
    handoff(tmp_path)
    with pytest.raises(Fail) as error:
        dictation.control(call, voice_types.DictationControl())
    assert error.value.kind == "conflict"
    assert peer.closed and call.connection.recording is None
