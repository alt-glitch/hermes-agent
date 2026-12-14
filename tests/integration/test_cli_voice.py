"""Run the terminal, key bindings and real local command providers with scripted PortAudio devices."""

import asyncio
import io
import sys
import threading
import wave
from collections.abc import Callable, Generator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from prompt_toolkit.application import create_app_session
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from tests.integration.test_rpc_wake import _Features, _Model, _Packages
from tests.integration.waiting import until_async

from hermes.agent import EndReason, Kind, Notice, Session, TurnEnded, TurnResult
from hermes.cli.repl.app import Repl
from hermes.cli.repl.conversation import Conversation
from hermes.cli.repl.display.view import View
from hermes.cli.repl.launch import Launch, Mode, Options
from hermes.cli.repl.voice import Phase, binding
from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.core.i18n import Strings
from pm import Extras


class Devices:
    """Microphone frames are fed by the test exactly when the app opens the stream."""

    PortAudioError = OSError

    def __init__(self) -> None:
        self.mic: Any = None
        self.played = bytearray()
        self.present = True
        self.start_count = 0
        self.play = threading.Event()
        self.play.set()

    def query_devices(self, *args: Any) -> dict[str, int]:
        return {"max_input_channels": int(self.present)}

    def check_input_settings(self, **kwargs: Any) -> None:
        pass

    def RawInputStream(self, *, blocksize: int, callback: Any, **kwargs: Any) -> Any:
        class Input:
            active = False

            def start(stream) -> None:
                assert self.mic is None
                self.mic = stream
                self.start_count += 1
                stream.active = True

            def abort(stream) -> None:
                stream.active = False

            def close(stream) -> None:
                self.mic = None

            def push(stream, data: bytes) -> None:
                assert stream.active and len(data) == blocksize * 2
                callback(data, blocksize, None, False)

            def __enter__(stream) -> Any:
                stream.start()
                return stream

            def __exit__(stream, *args: Any) -> None:
                stream.abort()
                stream.close()

        return Input()

    def RawOutputStream(self, **kwargs: Any) -> Any:
        class Output:
            def write(stream, data: bytes) -> None:
                self.played.extend(data)
                self.play.wait(timeout=3)

            def abort(stream) -> None:
                pass

            def __enter__(stream) -> Any:
                return stream

            def __exit__(stream, *args: Any) -> None:
                pass

        return Output()

    def say(self, *, silence: bool = False) -> None:
        if not silence:
            self.mic.push(b"\x00\x20" * 1600)
        for _ in range(10 if not silence else 100):
            self.mic.push(b"\x00\x00" * 1600)

    def wake(self) -> None:
        for _ in range(3):
            self.mic.push(b"\x64\x01" * 1280)


class Terminal:
    def __init__(self, home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.home = home
        self.printed = io.StringIO()
        self.devices = Devices()
        self.installs: list[str] = []
        self.turns: list[tuple[str, str]] = []
        self.closed: list[str] = []
        self.interrupted = threading.Event()
        self.pause_first_turn = False
        self.withheld = False
        self.keys: Any = None
        self.packages = _Packages(self.installs)
        monkeypatch.setattr(Extras, "load", lambda layout: self.packages)
        monkeypatch.setitem(sys.modules, "sounddevice", self.devices)
        module = SimpleNamespace(OpenWakeWordFeatures=_Features, OpenWakeWord=_Model)
        monkeypatch.setitem(sys.modules, "pyopen_wakeword", module)
        monkeypatch.setattr(_Features, "closed", [])
        with wave.open(str(home / "sample.wav"), "wb") as sample:
            sample.setparams((1, 2, 16000, 0, "NONE", ""))
            sample.writeframes(b"\x12\x34" * 400)
        (home / "config.yaml").write_text(
            "voice:\n  beep_enabled: false\n  silence_duration: 0.3\n  auto_tts: true\n"
            "  auto_tts_mode: voice_only\n  record_key: control+r\n  barge_in: false\n"
            "stt:\n  provider: scripted\n  providers:\n    scripted:\n"
            f"      command: cp {{input_path}} '{home}/take.wav' && cat '{home}/words'\n"
            "tts:\n  provider: scripted\n  providers:\n    scripted:\n"
            f"      command: cp {{input_path}} '{home}/reply' && cp '{home}/sample.wav' {{output_path}}\n"
        )

    def words(self, sentence: str) -> None:
        (self.home / "words").write_text(sentence)

    def run_turn(self, text: str, emit: Any, *, ahead: tuple[Notice, ...] = (), **kwargs: Any) -> None:
        # A spoken turn's guidance rides on the model's copy of the message (a GUIDANCE notice), not the prompt.
        self.turns.append((text, "".join(notice.body for notice in ahead if notice.kind is Kind.GUIDANCE)))
        if self.pause_first_turn and len(self.turns) == 1:
            assert self.interrupted.wait(timeout=6)
            emit(TurnEnded(TurnResult(EndReason.INTERRUPTED)))
            return
        emit(TurnEnded(TurnResult(EndReason.ANSWER, text="<think>private</think> **Welcome** back.",
                                  withheld=self.withheld)))

    async def run(self, script: Callable[[Repl], Any]) -> None:
        launch = Launch(Mode.REPL, None, None, False, False, Options())
        view = View(Strings(), color=False, out=self.printed)
        chat = Conversation(Home.at(self.home), {}, launch, view=view)
        repl = Repl(chat, launch)
        # What the status line reads of a route: its model, provider, address and stated window.
        route = SimpleNamespace(model="scripted", provider="custom", endpoint=SimpleNamespace(url="http://127.0.0.1:9/v1"),
                                quirks=SimpleNamespace(context_window=None))
        session = cast(Session, SimpleNamespace(id="example", route=route,
                                                run_turn=self.run_turn, end=self.closed.append, close=lambda: None,
                                                interrupt=self.interrupted.set))
        repl._adopt(session)
        repl._gateway_asked = True
        repl.titler.answered = lambda session, text: None
        chat.open = lambda *args, **kwargs: session
        with create_pipe_input() as stream, create_app_session(input=stream, output=DummyOutput()):
            app = repl.app = repl._build()
            self.keys = stream.send_text
            runner = asyncio.create_task(app.run_async(pre_run=repl._start))
            try:
                await self.until(lambda: app.is_running)
                await script(repl)
            finally:
                if app.is_running:
                    app.exit(result=0)
                await runner
                repl.speech.close()
        assert self.devices.mic is None

    async def until(self, check: Callable[[], Any]) -> None:
        await until_async(check, timeout=5.25, interval=0.015, why=self.printed.getvalue)


@pytest.fixture()
def term(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[Terminal]:
    yield Terminal(tmp_path, monkeypatch)


def test_voice_keys_speak_clean_answer_and_rearm_then_treat_stop_as_local(term: Terminal) -> None:
    async def script(repl: Repl) -> None:
        term.keys("/voice status\r/voice on\r")
        await term.until(lambda: repl.speech.enabled)
        assert "Ctrl+R" in term.printed.getvalue() and term.devices.mic is None
        term.keys("\x12")
        await term.until(lambda: term.devices.mic)
        term.words("/quit")
        term.devices.say()
        await term.until(lambda: term.devices.start_count == 2)
        assert term.turns[0][0] == "/quit" and "conversationally" in term.turns[0][1]
        assert (term.home / "reply").read_text() == "Welcome back."
        assert term.devices.played == b"\x12\x34" * 400
        with wave.open(str(term.home / "take.wav")) as recorded:
            assert recorded.getframerate() == 16000 and recorded.readframes(1) == b"\x00\x20"
        term.words("Stop!")
        term.devices.say()
        await term.until(lambda: not repl.speech.enabled)
        assert len(term.turns) == 1 and "Stop phrase detected" in term.printed.getvalue()
        assert list((term.home / "cache/voice").iterdir()) == []

    asyncio.run(term.run(script))


def test_voice_draft_preserves_input_unavailable_recovers_and_typed_stop_never_sends(term: Terminal) -> None:
    ConfigStore(term.home).set(("voice", "submit_mode"), "draft")

    async def script(repl: Repl) -> None:
        term.devices.present = False
        term.keys("/voice tts\r/voice\r")
        await term.until(lambda: "audio capture" in term.printed.getvalue())
        assert "Enable voice mode first" in term.printed.getvalue()
        term.devices.present = True
        term.keys("/voice on\r")
        await term.until(lambda: repl.speech.enabled)
        term.keys("/voice tts\rtyped\x12")
        await term.until(lambda: term.devices.mic)
        term.words("new text")
        term.devices.say()
        await term.until(lambda: repl.input.text == "typed new text")
        assert not repl.speech.tts and not repl.speech.continuous
        term.keys("\x03")
        await term.until(lambda: not repl.input.text)
        term.keys("stop.\r")
        await term.until(lambda: not repl.speech.enabled)
        assert not term.turns and "Stop phrase typed" in term.printed.getvalue()

    asyncio.run(term.run(script))


def test_wake_arms_persists_only_after_success_and_releases_before_one_shot(term: Terminal) -> None:
    store = ConfigStore(term.home)

    async def script(repl: Repl) -> None:
        term.keys("/wake on\r")
        await term.until(lambda: repl.speech.phase is Phase.LISTENING)
        assert store.user()["wake_word"]["enabled"] is True
        term.devices.wake()
        await term.until(lambda: term.devices.start_count == 2)
        assert term.closed == ["new_session"] and not repl.speech.continuous
        term.words("an actual question")
        term.devices.say()
        await term.until(lambda: repl.speech.phase is Phase.LISTENING)
        assert term.turns[0][0] == "an actual question" and term.devices.played
        term.keys("/wake status\r/wake\r")
        await term.until(lambda: not repl.speech.wanted and term.devices.mic is None)
        assert "LISTENING" in term.printed.getvalue() and store.user()["wake_word"]["enabled"] is False
        assert "wake-openwakeword" in term.installs

    asyncio.run(term.run(script))


def test_failed_wake_never_saves_and_explicit_gui_surface_does_not_open_terminal_mic(term: Terminal) -> None:
    store = ConfigStore(term.home)
    store.set(("wake_word", "provider"), "missing")

    async def script(repl: Repl) -> None:
        term.keys("/wake\r")
        await term.until(lambda: "Failed to start wake word" in term.printed.getvalue())
        assert not repl.speech.wanted and not store.user()["wake_word"].get("enabled")

    asyncio.run(term.run(script))
    store.set(("wake_word", "surface"), "gui")
    store.set(("wake_word", "enabled"), True)

    async def ignored(repl: Repl) -> None:
        assert not repl.speech.wanted and term.devices.start_count == 0

    asyncio.run(term.run(ignored))


def test_shortcut_aliases_and_conflicts() -> None:
    assert binding("control + spc") == (("c-space",), "Ctrl+Space")
    assert binding("option+ret") == (("escape", "enter"), "Alt+Enter")
    for invalid in ("ctrl+c", "ctrl+d", "super+k", "ctrl+alt+x", "b", "ctrl+return"):
        assert binding(invalid) == (("c-b",), "Ctrl+B")


def test_policy_veto_never_reaches_speech_provider_or_rearms_the_microphone(term: Terminal) -> None:
    term.withheld = True

    async def script(repl: Repl) -> None:
        term.keys("/voice on\r")
        await term.until(lambda: repl.speech.enabled)
        term.keys("\x12")
        await term.until(lambda: term.devices.mic)
        term.words("withheld utterance")
        term.devices.say()
        await term.until(lambda: term.turns and not repl.speech.continuous)
        assert not term.devices.played and not (term.home / "reply").exists()
        assert term.devices.start_count == 1 and term.devices.mic is None

    asyncio.run(term.run(script))


@pytest.mark.parametrize("playback", [False, True])
def test_barge_in_during_generation_or_playback_yields_the_microphone_to_the_correction(
    term: Terminal, playback: bool,
) -> None:
    ConfigStore(term.home).set(("voice", "barge_in"), True)
    term.pause_first_turn = not playback
    if playback:
        term.devices.play.clear()

    async def script(repl: Repl) -> None:
        term.keys("/voice on\r")
        await term.until(lambda: repl.speech.enabled)
        term.keys("\x12")
        await term.until(lambda: term.devices.mic)
        term.words("begin")
        term.devices.say()
        await term.until(lambda: term.devices.start_count == 2)
        if playback:
            await term.until(lambda: term.devices.played)
            for _ in range(5):   # playback grace
                term.devices.mic.push(b"\x00\x20" * 1600)
            await asyncio.sleep(0.15)
            assert not repl.speech.interjecting
        term.words("a correction")
        for _ in range(4):
            term.devices.mic.push(b"\x00\x20" * 1600)
        await term.until(lambda: "Voice interjection" in term.printed.getvalue())
        term.devices.play.set()
        for _ in range(4):
            term.devices.mic.push(b"\x00\x00" * 1600)
        await term.until(lambda: len(term.turns) == 2)
        assert term.interrupted.is_set() != playback
        assert [item[0] for item in term.turns] == ["begin", "a correction"]

    asyncio.run(term.run(script))


def test_dictation_partials_fall_back_to_one_complete_take_on_transport_failure(
    term: Terminal, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from hermes.tools.media.stt import streaming

    class Peer:
        def __init__(self, target: Any) -> None:
            self.count = 0

        def feed(self, block: bytes) -> str:
            self.count += 1
            if self.count > 1:
                raise OSError("controlled disconnect")
            return "draft so far"

        def close(self) -> None:
            pass

    monkeypatch.setattr(streaming, "plan", lambda *args, **kwargs: SimpleNamespace(sample_rate=16000))
    monkeypatch.setattr(streaming, "Stream", Peer)
    ConfigStore(term.home).set(("voice", "submit_mode"), "draft")

    async def script(repl: Repl) -> None:
        term.keys("/voice\r")
        await term.until(lambda: repl.speech.enabled)
        term.keys("\x12")
        await term.until(lambda: term.devices.mic)
        term.devices.mic.push(b"\x00\x20" * 1600)
        await term.until(lambda: "draft so far" in repl.speech.hint())
        term.words("complete draft")
        term.devices.say()
        await term.until(lambda: repl.input.text == "complete draft")
        assert not term.turns and "draft so far" not in repl.speech.hint()
        with wave.open(str(term.home / "take.wav")) as wav:
            assert wav.getnframes() == 5 * 1600

    asyncio.run(term.run(script))


def test_silence_stops_after_three_and_cancellation_drops_a_late_result(
    term: Terminal, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from hermes.tools.media import stt

    waiting, release = threading.Event(), threading.Event()

    def slow(*args: Any, **kwargs: Any) -> stt.Transcript:
        waiting.set()
        release.wait(timeout=4)
        return stt.Transcript.ok("stale result", "scripted")

    monkeypatch.setattr(stt, "transcribe", slow)

    async def script(repl: Repl) -> None:
        term.keys("/voice\r")
        await term.until(lambda: repl.speech.enabled)
        term.keys("\x12")
        for i in range(3):
            await term.until(lambda i=i: term.devices.start_count > i)
            term.devices.say(silence=True)
        await term.until(lambda: "3 times" in term.printed.getvalue())
        assert not repl.speech.continuous
        term.keys("\x12")
        await term.until(lambda: term.devices.mic)
        term.devices.say()
        await term.until(waiting.is_set)
        term.keys("\x03")
        await term.until(lambda: repl.speech.phase is None)
        release.set()
        term.keys("/voice off\r")
        await term.until(lambda: not repl.speech.enabled)
        assert not term.turns

    asyncio.run(term.run(script))
