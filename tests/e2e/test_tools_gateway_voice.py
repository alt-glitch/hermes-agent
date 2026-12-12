"""A voice note sent to the gateway is transcribed through the profile's `stt.*` settings and the
model reads the words in `main`'s shape (`"<words>"` then `[User sent audio: <path>]`); the real
`hermes gateway run` process, the loopback adapter, an OpenAI-shaped speech-to-text stand-in."""

import base64
from pathlib import Path

from tests.e2e.test_gateway_loopback import gateway, last_user, model_calls
from tests.integration.test_tools_tts import StandIn, audio, needs_ffmpeg

__all__ = ["gateway"]


@needs_ffmpeg
def test_a_voice_note_reaches_the_model_as_its_words(gateway, tmp_path: Path) -> None:
    with StandIn() as stt:
        stt.route("POST", "/v1/audio/transcriptions", (200, {"Content-Type": "text/plain"}, b" turn on the lights \n"))
        chat, log = gateway([{"text": "done"}], f"stt:\n  provider: openai\n  openai:\n    base_url: {stt.url}/v1\n")
        note = {"kind": "voice", "mime": "audio/ogg", "data": base64.b64encode(audio("ogg")).decode(), "duration": 1}
        chat.send("", files=[note])
        chat.until(lambda f: f["op"] == "send" and f["text"] == "done")
    saved = next((tmp_path / "home" / "cache" / "audio").iterdir())
    assert last_user(model_calls(log)[0]) == f'"turn on the lights"\n[User sent audio: {saved}]'
    assert stt.seen[-1].headers["authorization"] == "Bearer sk-fake"


def test_deferred_spoken_answer_attaches_the_clip_once_then_auto_reading_resumes(gateway, tmp_path: Path) -> None:
    """An explicit tool call already spoke this turn. Next turn gets an automatic voice reply."""
    calls = tmp_path / "rendered"
    config = ("voice:\n  auto_tts: true\nstreaming:\n  enabled: true\n"
              "tools:\n  tool_search:\n    enabled: true\n    defer: [text_to_speech]\n"
              "tts:\n  provider: scripted\n  providers:\n    scripted:\n      type: command\n      format: wav\n"
              f"      command: cat {{input_path}} >> '{calls}' && cp {{input_path}} {{output_path}}\n")
    step = {"tool_calls": [{"name": "tool_call", "arguments": {
        "calls": [{"name": "text_to_speech", "arguments": {"text": "explicit words"}}]}}]}
    chat, log = gateway([step, {"text": "Sent."}, {"text": "automatic words"}], config)
    first = chat.send("Send me a voice note")
    chat.until(lambda f: f.get("text") == "Sent.")
    posted = chat.until(lambda f: f.get("file") and f.get("reply_to") == first)
    assert posted["file"]["kind"] == "audio"
    assert Path(posted["file"]["path"]).read_text() == "explicit words"
    second = chat.send("What next?")
    chat.until(lambda f: f.get("file", {}).get("kind") == "voice" and f.get("reply_to") == second)
    assert calls.read_text() == "explicit wordsautomatic words"
    assert len([f for f in chat.frames if "file" in f]) == 2
    assert len(model_calls(log)) == 3
