"""Connection isolation, engine boundary, one-shot matching and release, with no microphone or downloads."""

import base64
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, ClassVar

import pytest
from tests.integration.test_rpc_settings import Client

from hermes.core.home import Home
from hermes.rpc import assembly
from hermes.rpc.handlers.wake import control
from hermes.rpc.server import Call, Connection, Fail
from hermes.rpc.voice_types import WakeControl
from hermes.tools.media.stt import HomeSpeech
from hermes.tools.media.wake import Listener, Plan


def test_wake_disabled_by_default_and_pinned_provider_does_not_fall_back(tmp_path: Path,
                                                                          monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PORCUPINE_ACCESS_KEY", raising=False)
    client = Client(tmp_path)
    try:
        status = client.ok("wake.control")
        assert not status["enabled"] and status["token"] == ""
        assert client.fails("wake.control", {"action": "start"}) == "unsupported"
        client.ok("config.set", {"changes": {"wake_word.provider": "porcupine", "wake_word.enabled": True,
                                             "wake_word.surface": "cli", "wake_word.capture": "client"}})
        assert not client.ok("wake.control")["enabled"]
        client.ok("config.set", {"changes": {"wake_word.surface": "gui"}})
        assert client.ok("wake.control")["provider"] == "porcupine"
        assert "PORCUPINE_ACCESS_KEY" in client.call("wake.control", {"action": "start"})["error"]["message"]
    finally:
        client.close()


class _Packages:
    def __init__(self, installed: list[str]) -> None:
        self.installed = installed

    def ensure(self, name: str) -> None:
        self.installed.append(name)

    def ensure_tool(self, name: str) -> None:
        self.installed.append(name)

    def available(self, name: str) -> bool:
        return name in self.installed

    def supported(self, name: str) -> bool:
        return True


class _Features:
    closed: ClassVar[list[str]] = []

    @classmethod
    def from_builtin(cls) -> _Features:
        return cls()

    def process_streaming(self, data: bytes) -> list[float]:
        return [data[0] / 100]

    def close(self) -> None:
        self.closed.append("features")


class _Model:
    @classmethod
    def from_model(cls, model: str) -> _Model:
        assert Path(model).read_bytes()[4:8] == b"TFL3"
        return cls()

    def process_streaming(self, score: float) -> list[float]:
        return [score]

    def close(self) -> None:
        _Features.closed.append("model")


def test_wake_requires_consecutive_matches_and_releases_on_fire_stop_disconnect(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from hermes.rpc.handlers import voice

    (tmp_path / "config.yaml").write_text("wake_word:\n  enabled: true\n  capture: client\n  confirmation_frames: 2\n")
    installed: list[str] = []
    modules = SimpleNamespace(OpenWakeWordFeatures=_Features, OpenWakeWord=_Model)
    monkeypatch.setitem(sys.modules, "pyopen_wakeword", modules)
    monkeypatch.setattr(_Features, "closed", [])
    extras = _Packages(installed)
    monkeypatch.setattr(voice, "context", lambda home: HomeSpeech.of(home, {}, extras))
    app = assembly.start(Home.at(tmp_path))
    try:
        first = Call(Connection(send=lambda _: None), app.services)
        second = Call(Connection(send=lambda _: None), app.services)
        start = WakeControl(action="start")
        active = control(first, start)
        assert active.frame_length == 1280
        assert installed == ["wake-openwakeword"]
        with pytest.raises(Fail, match="already listening"):
            control(second, start)
        with pytest.raises(Fail, match="no longer active"):
            control(second, WakeControl(action="stop", token=active.token))
        with pytest.raises(Fail, match="mono"):
            control(first, WakeControl(action="feed", token=active.token, pcm="A==="))
        for score, detected in [(80, False), (59, False), (60, False), (80, True)]:
            frame = base64.b64encode(bytes([score, 0]) * active.frame_length).decode()
            match = control(first, WakeControl(action="feed", token=active.token, pcm=frame))
            assert match.detected == detected
            if match.detected:
                assert match.profile == "default" and not match.token and match.start_new_session
        assert _Features.closed == ["model", "features"]
        another = control(second, start)
        app.dispatcher.closed(second.connection)
        assert _Features.closed == ["model", "features"] * 2
        new = control(first, start)
        assert new.token not in (active.token, another.token)
        with pytest.raises(Fail, match="no longer active"):
            control(first, WakeControl(action="stop", token=active.token))
        assert not control(first, WakeControl(action="stop", token=new.token)).token
        assert _Features.closed == ["model", "features"] * 3
    finally:
        app.close()


def test_wake_local_capture_is_released_after_poll(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "config.yaml").write_text("wake_word:\n  enabled: true\n  provider: porcupine\n  capture: local\n"
                                          "  sensitivity: 0.8\n  input_device: Kitchen\n")
    installed: list[str] = []

    class Mic:
        active = False

        def __init__(self, **kwargs: Any) -> None:
            assert kwargs["blocksize"] == 512 and kwargs["device"] == "Kitchen"
            self.callback = kwargs["callback"]

        def start(self) -> None:
            self.active = True
            self.callback(b"\1\0" * 512, 512, None, None)

        def abort(self) -> None:
            self.active = False

        def close(self) -> None:
            assert not self.active
            installed.append("close")

    def model(**kwargs: Any) -> Any:
        assert kwargs["sensitivities"] == pytest.approx([0.2]) and kwargs["keywords"] == ["jarvis"]
        return SimpleNamespace(frame_length=512, process=lambda data: 0 if data[0] == 1 else -1,
                               delete=lambda: installed.append("delete"))

    monkeypatch.setitem(sys.modules, "pvporcupine", SimpleNamespace(create=model))
    monkeypatch.setitem(sys.modules, "sounddevice", SimpleNamespace(RawInputStream=Mic,
                                                                   check_input_settings=lambda **kwargs: None))
    packages = _Packages(installed)
    speech = HomeSpeech.of(Home.at(tmp_path), {"PORCUPINE_ACCESS_KEY": "test"}, packages)
    listener = Listener(speech, Plan.of(speech))
    try:
        assert listener.poll() == "default"
    finally:
        listener.close()
    assert installed == ["wake-porcupine", "audio-io", "close", "delete"]


def test_sherpa_matches_a_second_enrolled_profile_and_removes_keyword_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    model = tmp_path / "model"
    model.mkdir()
    for name in ("encoder-test.onnx", "decoder-test.onnx", "joiner-test.onnx", "tokens.txt", "bpe.model"):
        (model / name).touch()
    (tmp_path / "config.yaml").write_text("wake_word:\n  enabled: true\n  capture: client\n  provider: sherpa\n"
                                          f"  sherpa:\n    model_dir: {model.as_posix()}\n")
    for name, config in {"studio": "wake_word:\n  enabled: true\n  phrase: hey painter\n",
                         "kitchen": "wake_word:\n  enabled: false\n", "broken": "wake_word: ["}.items():
        folder = tmp_path / "profiles" / name
        folder.mkdir(parents=True)
        (folder / "config.yaml").write_text(config)
    folders: list[Path] = []

    def tokenize(phrases: list[str], **kwargs: Any) -> list[list[str]]:
        assert phrases == ["HEY HERMES", "HEY PAINTER"]
        return [phrase.split() for phrase in phrases]

    class Spotter:
        def __init__(self, **kwargs: Any) -> None:
            keywords = Path(kwargs["keywords_file"])
            assert keywords.read_text().splitlines() == ["HEY HERMES @WAKE0", "HEY PAINTER @WAKE1"]
            folders.append(keywords)
            assert abs(kwargs["keywords_threshold"] - 0.29) < 1e-6

        def create_stream(self) -> Any:
            return SimpleNamespace(accept_waveform=lambda rate, pcm: None)

        def is_ready(self, stream: Any) -> bool:
            return True

        def decode_stream(self, stream: Any) -> None:
            pass

        def get_result(self, stream: Any) -> str:
            return "WAKE1"

    monkeypatch.setitem(sys.modules, "sherpa_onnx", SimpleNamespace(text2token=tokenize, KeywordSpotter=Spotter))
    monkeypatch.setitem(sys.modules, "numpy", SimpleNamespace(float32="float32", frombuffer=lambda block, dtype:
                                                            SimpleNamespace(astype=lambda target: 1)))
    speech = HomeSpeech.of(Home.at(tmp_path), {"HERMES_DISABLE_LAZY_INSTALLS": "1"}, _Packages([]))
    listener = Listener(speech, Plan.of(speech))
    try:
        assert listener.feed(b"\0" * 2560) == "studio"
    finally:
        listener.close()
    assert folders and not folders[0].exists()
