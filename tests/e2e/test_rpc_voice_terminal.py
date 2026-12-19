"""The terminal's voice on this machine, through the real server over stdio (`python -m hermes.rpc --stdio`) with a
stand-in PortAudio (`tests/e2e/fake_audio`) and command providers for speech in and out: what a take hears is
filtered as `main` filters it before a message goes out (`speech/voice_mode_transcript.py`): a bare stop phrase ends
the voice chat, a phrase Whisper invents on silence is silence, and the reply just read aloud coming back over the
microphone is silence; `peek` reports the take that runs; `voice.play` reads a reply aloud, and a take starting
silences it first (the person cuts in, `main` #40010)."""

import wave
from pathlib import Path
from typing import Any

import pytest
from tests.e2e import test_rpc_conversation as conversation
from tests.integration.waiting import until

pytestmark = pytest.mark.platforms("linux")
world, stdio = conversation.world, conversation.stdio
FAKE_AUDIO = Path(__file__).parent / "fake_audio"


@pytest.fixture
def speech(world: Any, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A home whose transcription answers the next line of `heard` and whose voice writes `said` and a 2 s clip."""
    pytest.importorskip("numpy", reason="the audio-io extra is not installed")
    home, _log = world([])
    (home / "heard").write_text("")
    with wave.open(str(home / "clip.wav"), "wb") as clip:
        clip.setparams((1, 2, 16000, 0, "NONE", ""))
        clip.writeframes(b"\x00\x10" * 32000)
    with (home / "config.yaml").open("a") as config:
        config.write("voice:\n  beep_enabled: false\n  silence_duration: 0.3\n  max_recording_seconds: 3\n"
                     "  stop_phrases: [stop, that will do]\n"
                     "stt:\n  provider: scripted\n  providers:\n    scripted:\n"
                     f"      command: head -n 1 '{home}/heard' && sed -i 1d '{home}/heard'\n"
                     "tts:\n  provider: scripted\n  providers:\n    scripted:\n      type: command\n      format: wav\n"
                     f"      command: cat {{input_path}} >> '{home}/said' && cp '{home}/clip.wav' {{output_path}}\n")
    monkeypatch.setenv("PYTHONPATH", str(FAKE_AUDIO))
    monkeypatch.setenv("FAKE_MICROPHONE", "speech")
    return home


def _refused(peer: Any, params: dict[str, Any]) -> str:
    ident = peer.request("wake.control", params)
    peer.pump(lambda: ident in peer.replies, timeout=60)
    return peer.replies.pop(ident)["error"]["message"]


def _take(peer: Any) -> dict[str, Any]:
    return peer.call("voice.record", {"action": "start"}, timeout=60)["outcome"]


def test_a_take_is_filtered_as_main_filters_it(speech: Path, stdio: Any) -> None:
    (speech / "heard").write_text("That will do.\nStop doing that and try again\nThank you.\nbye\n")
    peer, _ = stdio(None)
    assert _take(peer) == {"kind": "stop_phrase", "text": "That will do."}
    assert _take(peer) == {"kind": "heard", "text": "Stop doing that and try again"}   # a phrase, not the whole
    assert _take(peer) == {"kind": "silent"}                                            # Whisper on silence
    assert _take(peer) == {"kind": "heard", "text": "bye"}                              # the one it keeps
    assert peer.call("voice.record", {"action": "peek"})["outcome"] == {"kind": "live", "phase": "idle",
                                                                       "partial": ""}


def test_a_reply_read_aloud_is_not_heard_back_and_a_take_cuts_it_off(speech: Path, stdio: Any,
                                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    reply = "The lights in the kitchen are on now."
    (speech / "heard").write_text("the lights in the kitchen are on now\nwhat about the porch\n")
    peer, _ = stdio(None)
    assert peer.call("voice.play", {"text": reply}, timeout=60) == {"outcome": "played", "reason": ""}
    assert (speech / "said").read_text() == reply
    assert _take(peer) == {"kind": "silent"}            # the speakers' echo within ten seconds
    assert _take(peer) == {"kind": "heard", "text": "what about the porch"}

    monkeypatch.setenv("FAKE_SPEAKER", "realtime")      # a 2 s clip takes 2 s to play
    opened = speech / "speaker-opened"
    monkeypatch.setenv("FAKE_SPEAKER_OPENED", str(opened))
    monkeypatch.setenv("FAKE_MICROPHONE", "forever")
    mic, spoke = speech / "mic-opened", speech / "mic-spoke"
    monkeypatch.setenv("FAKE_MICROPHONE_OPENED", str(mic))
    monkeypatch.setenv("FAKE_MICROPHONE_SPOKE", str(spoke))
    (speech / "heard").write_text("wait a moment\n")
    talker, _ = stdio(None)
    playing = talker.request("voice.play", {"text": "A long answer that is still being read."})
    until(opened.exists, timeout=60)
    take = talker.request("voice.record", {"action": "start"})
    talker.pump(lambda: playing in talker.replies, timeout=60)
    assert talker.replies[playing]["result"] == {"outcome": "stopped", "reason": ""}
    until(mic.exists, timeout=60)
    assert talker.call("voice.record", {"action": "peek"})["outcome"] == {"kind": "live", "phase": "recording",
                                                                         "partial": ""}
    assert talker.call("voice.play", {"text": "Not now."})["outcome"] == "busy"      # the take holds the device
    until(spoke.exists, timeout=60)                     # it has voice to transcribe before the Stop
    assert talker.call("voice.record", {"action": "stop"})["outcome"] == {"kind": "stopped", "running": True}
    talker.pump(lambda: take in talker.replies, timeout=60)
    assert talker.replies[take]["result"]["outcome"] == {"kind": "heard", "text": "wait a moment"}


def test_the_terminal_arms_the_wake_word_as_mains_wake_commands(speech: Path, stdio: Any,
                                                                monkeypatch: pytest.MonkeyPatch) -> None:
    """`main`'s terminal: at start the listener arms only when the profile enables wake words for the terminal;
    `/wake on` (`persist`) arms it anyway and saves `wake_word.enabled` once it listens, never when it fails;
    `/wake off` stops it and saves it off. The stand-in microphone's voice is the phrase."""
    config = speech / "config.yaml"
    monkeypatch.setenv("FAKE_MICROPHONE", "silence")
    peer, _ = stdio(None, client="tui")
    assert _refused(peer, {"action": "start"}).startswith("Wake words are off for the terminal")
    with config.open("a") as text:
        text.write("wake_word:\n  provider: missing\n")
    assert "supported wake word provider" in _refused(peer, {"action": "start", "persist": True})
    assert "enabled: true" not in config.read_text()
    config.write_text(config.read_text().replace("provider: missing", "provider: openwakeword"))
    armed = peer.call("wake.control", {"action": "start", "persist": True})
    assert (armed["phrase"], armed["provider"], armed["persisted"]) == ("hey hermes", "openwakeword", True)
    assert "wake_word:\n  provider: openwakeword\n  enabled: true" in config.read_text()
    assert peer.call("wake.control", {"action": "feed", "token": armed["token"]})["detected"] is False
    stopped = peer.call("wake.control", {"action": "stop", "persist": True})
    assert (stopped["stopped"], stopped["persisted"]) == (True, True)
    assert "enabled: false" in config.read_text()

    monkeypatch.setenv("FAKE_MICROPHONE", "forever")
    config.write_text(config.read_text().replace("enabled: false", "enabled: true"))
    listener, _ = stdio(None, client="tui")
    token = listener.call("wake.control", {"action": "start"})["token"]   # the profile enables it now
    heard = until(lambda: (status := listener.call("wake.control", {"action": "feed", "token": token}))["detected"]
                  and status, timeout=60)
    assert heard["profile"] == "default" and heard["start_new_session"] is True


def test_a_barge_take_listens_through_the_reply_and_the_person_talking_cuts_it(
        speech: Path, stdio: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """`voice.barge_in` (main's full-duplex listener, the classic prompt's interjection): a barge take only listens
    while the agent works and while its reply is read (the speakers are not busy for it); once the person starts
    talking it records, and the reply being read stops. Stopped before anyone spoke, it heard nothing."""
    mic = speech / "mic"
    mic.write_text("silence\n")
    monkeypatch.setenv("FAKE_MICROPHONE_SCRIPT", str(mic))
    monkeypatch.setenv("FAKE_SPEAKER", "realtime")      # the 2 s clip plays for 2 s
    opened = speech / "speaker-opened"
    monkeypatch.setenv("FAKE_SPEAKER_OPENED", str(opened))
    (speech / "heard").write_text("no wait the other one\n")
    peer, _ = stdio(None)
    quiet = peer.request("voice.record", {"action": "start", "barge": True})
    until(lambda: peer.call("voice.record", {"action": "peek"})["outcome"]["phase"] == "listening", timeout=60)
    assert peer.call("voice.record", {"action": "stop"})["outcome"] == {"kind": "stopped", "running": True}
    peer.pump(lambda: quiet in peer.replies, timeout=60)
    assert peer.replies[quiet]["result"]["outcome"] == {"kind": "stopped", "running": True}

    take = peer.request("voice.record", {"action": "start", "barge": True})
    until(lambda: peer.call("voice.record", {"action": "peek"})["outcome"]["phase"] == "listening", timeout=60)
    playing = peer.request("voice.play", {"text": "A long answer that is still being read."})
    until(opened.exists, timeout=60)                    # the reply plays while the take listens
    mic.write_text("forever\n")                         # the person starts talking over it
    peer.pump(lambda: playing in peer.replies, timeout=60)
    assert peer.replies[playing]["result"] == {"outcome": "stopped", "reason": ""}
    assert peer.call("voice.record", {"action": "peek"})["outcome"]["phase"] in ("recording", "transcribing")
    mic.write_text("silence\n")
    peer.pump(lambda: take in peer.replies, timeout=60)
    assert peer.replies[take]["result"]["outcome"] == {"kind": "heard", "text": "no wait the other one"}
