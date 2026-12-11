"""A voice note sent to the gateway is transcribed through the profile's `stt.*` settings and the
model reads the words in `main`'s shape (`"<words>"` then `[User sent audio: <path>]`); the real
`hermes gateway run` process, the loopback adapter, an OpenAI-shaped speech-to-text stand-in."""
from __future__ import annotations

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
