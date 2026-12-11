"""SPK-1: one profile's voice endpoint resolves the same way on every path.

For any `openai` config block (key, base URL with stray whitespace, a private keyless server), any OpenAI
key variables, gateway token and stored selection, the text_to_speech availability check, synthesis and
transcription reach the same (base URL, key), or all three refuse. When that base is the local stand-in,
the requests really made by `text_to_speech` and `transcribe` carry the same Authorization and path prefix.

Baseline counterexamples (`main`): a whitespace `tts.openai.base_url` with OPENAI_API_KEY set is stripped
by STT but sent raw by TTS; a keyless `base_url: http://127.0.0.1:8000/v1` makes STT available and TTS not.
"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any

from hypothesis import HealthCheck, event, example, given, settings
from hypothesis import strategies as st
from tests.integration.test_tools_tts import Packages, StandIn, context

from hermes.tools.media.stt import Settings, provider, transcribe
from hermes.tools.media.tts import EndpointUnavailable, openai_audio, ready, selection, text_to_speech

BASES = ["", "   ", "https://proxy.example/v1", "http://127.0.0.1:9/v1", " http://10.1.2.3:8000/v1 ", "STANDIN"]
blocks = st.fixed_dictionaries({}, optional={"api_key": st.sampled_from(["", "cfg-key"]),
                                             "base_url": st.just("STANDIN") | st.sampled_from(BASES)})
environs = st.fixed_dictionaries({}, optional={"VOICE_TOOLS_OPENAI_KEY": st.just("voice-key"),
                                               "OPENAI_API_KEY": st.sampled_from(["", "env-key"]),
                                               "TOOL_GATEWAY_USER_TOKEN": st.just("nous-token")})
choices = st.sampled_from([None, "provider: openai", "provider: nous", "use_gateway: true"])


def _yaml(section: str, block: dict[str, Any], *choice: str) -> str:
    lines = [f"{section}:", *(f"  {c}" for c in choice), "  openai:" if block else "  openai: {}"]
    return "\n".join([*lines, *(f"    {key}: {json.dumps(value)}" for key, value in block.items())]) + "\n"


def _resolve(capability: str, block: dict[str, Any], choice: str | None, environ: dict[str, str]) -> Any:
    chosen = selection({capability: dict([choice.split(": ")]) if choice else {}}, capability)
    try:
        endpoint = openai_audio(capability, block, chosen, environ)
    except EndpointUnavailable as error:
        return ("refused", str(error).replace(capability, "<cap>"))
    return (endpoint.base_url, endpoint.api_key, endpoint.managed)


@given(block=blocks, environ=environs, choice=choices)
@example(block={"base_url": "   "}, environ={"OPENAI_API_KEY": "env-key"}, choice="provider: openai")
@example(block={"base_url": "http://127.0.0.1:9/v1"}, environ={}, choice="provider: openai")
@settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
def test_every_path_reaches_the_same_endpoint(block: dict[str, Any], environ: dict[str, str],
                                              choice: str | None) -> None:
    with StandIn() as vendor, tempfile.TemporaryDirectory() as tmp:
        vendor.route("POST", "/v1/audio/speech", (200, {"Content-Type": "audio/mpeg"}, b"ID3" + b"\0" * 64))
        vendor.route("POST", "/v1/audio/transcriptions", (200, {"Content-Type": "text/plain"}, b"heard"))
        block = {k: (f"  {vendor.url}/v1 " if v == "STANDIN" else v) for k, v in block.items()}
        tts_side = _resolve("tts", block, choice, environ)
        stt_side = _resolve("stt", block, choice, environ)
        assert tts_side == stt_side
        refused = tts_side[0] == "refused"
        # text_to_speech reaches the OpenAI backend only when tts.provider names it; transcription
        # also reaches it by autodetect (no provider written).
        tts_choice = {None: None, "use_gateway: true": ("provider: openai", "use_gateway: true")}.get(
            choice, (choice,))
        stt_ctx = context(Path(tmp) / "s", _yaml("stt", block, *((choice,) if choice else ())), environ)
        assert (provider(Settings.of(stt_ctx)) == "openai") is not refused
        if tts_choice is None:
            return
        tts_ctx = context(Path(tmp) / "t", _yaml("tts", block, *tts_choice), environ)
        assert ready(tts_ctx.config.get("tts"), tts_ctx.config.user, tts_ctx.environ, Packages(), True) is not refused
        if refused or tts_side[0] != f"{vendor.url}/v1":
            return
        event("both requests made against the stand-in")
        spoken = json.loads(text_to_speech({"text": "Hello.", "output_path": "o.mp3"}, tts_ctx))
        clip = Path(tmp) / "c.ogg"
        clip.write_bytes(b"OggS" + b"\0" * 64)
        heard = transcribe(clip, stt_ctx).to_dict()
    assert spoken["success"] and heard["success"], (spoken, heard)
    speech, transcription = vendor.seen
    assert speech.headers["authorization"] == transcription.headers["authorization"] == f"Bearer {tts_side[1]}"
