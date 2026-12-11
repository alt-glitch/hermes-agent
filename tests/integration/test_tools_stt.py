"""transcribe() against recording HTTP stand-ins and real child processes: each provider's multipart
request, provider selection (explicit and autodetect order), the command providers, the container retry,
and the refusals with `main`'s wording."""
from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from typing import Any

import pytest
from tests.integration.test_tools_tts import Packages, Seen, StandIn, audio, context, needs_ffmpeg

from hermes.tools.media.stt import Transcript, transcribe


@pytest.fixture
def vendor():
    with StandIn() as stand_in:
        yield stand_in


@pytest.fixture
def clip(tmp_path: Path) -> Path:
    path = tmp_path / "note.ogg"
    path.write_bytes(audio("ogg"))
    return path


def run(tmp_path: Path, clip: Path, config: str, env: dict[str, str], *installed: str) -> dict[str, Any]:
    ctx = context(tmp_path / "home", config, {"HERMES_LOCAL_STT_LANGUAGE": "", **env}, packages=Packages(*installed))
    return transcribe(clip, ctx).to_dict()


@needs_ffmpeg
def test_openai_groq_deepinfra_requests(tmp_path: Path, vendor: StandIn, clip: Path) -> None:
    vendor.route("POST", "/oa/audio/transcriptions", lambda seen: (
        (200, {"Content-Type": "text/plain"}, b" hello there \n") if seen.form()["model"] == "whisper-1"
        else (200, {}, b'{"text": "language en<asr_text> json text"}')))
    vendor.route("POST", "/groq/audio/transcriptions", (200, {"Content-Type": "text/plain"}, b"groq words"))
    vendor.route("POST", "/di/audio/transcriptions", (200, {}, b'{"text": "deep"}'))
    vendor.route("GET", "/di/models", (200, {}, json.dumps({"data": [
        {"id": "chat-model", "metadata": {"tags": ["chat"]}}, {"id": "openai/whisper-large-v3", "metadata": {
            "tags": ["stt"]}}]}).encode()))
    base = f"stt:\n  openai:\n    base_url: {vendor.url}/oa\n"
    assert run(tmp_path, clip, base, {"OPENAI_API_KEY": "sk"}) == {
        "success": True, "transcript": "hello there", "provider": "openai"}
    sent = vendor.seen[-1]
    assert (sent.path, sent.headers["authorization"]) == ("/oa/audio/transcriptions", "Bearer sk")
    assert sent.form() == {"model": "whisper-1", "response_format": "text", "language": "en",
                           "file": ("note.ogg", clip.read_bytes())}
    json_model = (f"stt:\n  prompt: names Zyx\n  language: ''\n  openai:\n    base_url: {vendor.url}/oa\n"
                  "    model: gpt-4o-transcribe\n")
    assert run(tmp_path, clip, json_model, {"OPENAI_API_KEY": "sk"})["transcript"] == "json text"
    assert vendor.seen[-1].form() == {"model": "gpt-4o-transcribe", "response_format": "json", "prompt": "names Zyx",
                                      "file": ("note.ogg", clip.read_bytes())}
    assert run(tmp_path, clip, "stt:\n  provider: groq\n", {"GROQ_API_KEY": "gk", "GROQ_BASE_URL": f"{vendor.url}/groq"}
               ) == {"success": True, "transcript": "groq words", "provider": "groq"}
    assert vendor.seen[-1].form()["model"] == "whisper-large-v3-turbo"
    assert run(tmp_path, clip, f"stt:\n  provider: deepinfra\n  deepinfra:\n    base_url: {vendor.url}/di\n",
               {"DEEPINFRA_API_KEY": "dk", "DEEPINFRA_BASE_URL": f"{vendor.url}/di"})["transcript"] == "deep"
    assert vendor.seen[-2].query == {"filter": ["true"], "sort_by": ["hermes"]}
    assert vendor.seen[-1].form()["model"] == "openai/whisper-large-v3"


@needs_ffmpeg
def test_rejected_container_is_transcoded_once(tmp_path: Path, vendor: StandIn, clip: Path) -> None:
    def answer(seen: Seen) -> tuple[int, dict[str, str], bytes]:
        if seen.form()["file"][0].endswith(".ogg"):
            return 400, {}, b'{"error": {"message": "Unsupported file format ogg"}}'
        return 200, {}, b'{"text": "after transcode"}'
    vendor.route("POST", "/v1/audio/transcriptions", answer)
    config = f"stt:\n  openai:\n    base_url: {vendor.url}/v1\n    model: gpt-4o-mini-transcribe\n"
    assert run(tmp_path, clip, config, {"OPENAI_API_KEY": "sk"})["transcript"] == "after transcode"
    retried = vendor.seen[-1].form()["file"]
    assert retried[0] == "note-stt.m4a" and retried[1][4:8] == b"ftyp"


@needs_ffmpeg
def test_xai_elevenlabs_mistral_requests(tmp_path: Path, vendor: StandIn, clip: Path) -> None:
    vendor.route("POST", "/x/stt", (200, {}, b'{"text": " grok words ", "language": "en", "duration": 1.0}'))
    vendor.route("POST", "/el/speech-to-text", (200, {}, b'{"text": "scribe words"}'))
    vendor.route("POST", "/v1/audio/transcriptions", (200, {}, b'{"text": "voxtral words"}'))
    xai = run(tmp_path, clip, "stt:\n  provider: xai\n", {"XAI_API_KEY": "xk", "XAI_STT_BASE_URL": f"{vendor.url}/x"})
    assert xai == {"success": True, "transcript": "grok words", "provider": "xai"}
    sent = vendor.seen[-1]
    assert sent.headers["authorization"] == "Bearer xk" and sent.headers["user-agent"].startswith("Hermes-Agent/")
    assert {k: v for k, v in sent.form().items() if k != "file"} == {
        "model": "grok-voice-transcribe-2.0", "language": "en", "format": "true"}
    eleven = run(tmp_path, clip, f"stt:\n  provider: elevenlabs\n  elevenlabs:\n    base_url: {vendor.url}/el\n"
                                 "    language_code: spa\n    diarize: 'yes'\n", {"ELEVENLABS_API_KEY": "ek"})
    assert eleven["transcript"] == "scribe words" and vendor.seen[-1].headers["xi-api-key"] == "ek"
    assert {k: v for k, v in vendor.seen[-1].form().items() if k != "file"} == {
        "model_id": "scribe_v2", "tag_audio_events": "false", "diarize": "true", "language_code": "spa"}
    mistral_config = f"stt:\n  provider: mistral\n  mistral:\n    base_url: {vendor.url}\n"
    assert run(tmp_path, clip, mistral_config, {"MISTRAL_API_KEY": "mk"})["error"].startswith("No STT provider")
    assert run(tmp_path, clip, mistral_config, {"MISTRAL_API_KEY": "mk"}, "mistral")["transcript"] == "voxtral words"
    assert vendor.seen[-1].headers["authorization"] == "Bearer mk"
    assert vendor.seen[-1].form()["model"] == "voxtral-mini-latest"


@needs_ffmpeg
def test_rest_failures_and_silence(tmp_path: Path, vendor: StandIn, clip: Path) -> None:
    vendor.route("POST", "/x/stt", (403, {}, b'{"error": {"message": "spending limit"}}'))
    vendor.route("POST", "/el/speech-to-text", (200, {}, b'{"text": ""}'))
    assert run(tmp_path, clip, f"stt:\n  provider: xai\n  xai:\n    base_url: {vendor.url}/x\n",
               {"XAI_API_KEY": "k"}) == {"success": False, "transcript": "",
                                         "error": "xAI STT API error (HTTP 403): spending limit"}
    assert run(tmp_path, clip, f"stt:\n  provider: elevenlabs\n  elevenlabs:\n    base_url: {vendor.url}/el\n",
               {"ELEVENLABS_API_KEY": "k"}) == {"success": False, "transcript": "",
                                                "error": "ElevenLabs STT returned empty transcript", "no_speech": True}


@pytest.mark.parametrize(("env", "installed", "chosen"), [
    ({}, (), "none"),
    ({"DEEPINFRA_API_KEY": "1", "ELEVENLABS_API_KEY": "1"}, (), "elevenlabs"),
    ({"DEEPINFRA_API_KEY": "1", "XAI_API_KEY": "1", "ELEVENLABS_API_KEY": "1"}, (), "xai"),
    ({"MISTRAL_API_KEY": "1", "XAI_API_KEY": "1"}, (), "xai"),
    ({"MISTRAL_API_KEY": "1", "XAI_API_KEY": "1"}, ("mistral",), "mistral"),
    ({"OPENAI_API_KEY": "1", "MISTRAL_API_KEY": "1"}, ("mistral",), "openai"),
    ({"OPENAI_API_KEY": "1", "GROQ_API_KEY": "1"}, (), "groq"),
    ({"GROQ_API_KEY": "1"}, ("stt-whisper",), "local"),
    ({"GROQ_API_KEY": "1", "HERMES_LOCAL_STT_COMMAND": "whisper {input_path}"}, (), "local_command"),
])
def test_autodetect_order(tmp_path: Path, env: dict[str, str], installed: tuple[str, ...], chosen: str) -> None:
    from hermes.tools.media.stt import Settings, provider

    ctx = context(tmp_path / "home", "", {"PATH": "/nonexistent", **env}, packages=Packages(*installed))
    assert provider(Settings.of(ctx)) == chosen


def test_explicit_choices_and_refusals(tmp_path: Path, clip: Path) -> None:
    assert run(tmp_path, clip, "stt:\n  provider: groq\n", {})["error"].startswith("No STT provider available.")
    assert run(tmp_path, clip, "stt:\n  provider: openai\n", {}) == {"success": False, "transcript": "", "error": (
        "stt is configured to use openai (set via hermes tools), but neither stt.openai.api_key in config nor "
        "VOICE_TOOLS_OPENAI_KEY/OPENAI_API_KEY is set. Run 'hermes tools' to change it.")}
    assert run(tmp_path, clip, "stt:\n  provider: Whatever\n", {}) == {
        "success": False, "transcript": "", "error": (
            "stt.provider='whatever' is set but no built-in, command, or plugin provider registered that name. Run "
            "`hermes plugins list` to see installed STT plugins, or configure a command provider under "
            "`stt.providers.whatever.command`."), "provider": "whatever", "error_type": "provider_not_registered"}
    assert run(tmp_path, clip, "stt:\n  enabled: 'false'\n", {})["error"] == (
        "STT is disabled in config.yaml (stt.enabled: false).")
    other = tmp_path / "note.xyz"
    other.write_bytes(b"x")
    assert run(tmp_path, other, "", {})["error"].startswith("Unsupported format: .xyz. Supported: .aac, .caf")
    assert run(tmp_path, tmp_path / "gone.ogg", "", {})["error"] == f"Audio file not found: {tmp_path / 'gone.ogg'}"
    link = tmp_path / "link.ogg"
    link.symlink_to(clip)
    assert run(tmp_path, link, "", {})["error"] == f"Path is a symbolic link: {link}"
    secret = tmp_path / "home" / ".env"
    assert run(tmp_path, secret, "", {})["error"].startswith(f"Access denied: {secret} is a Hermes credential store")
    assert run(tmp_path, tmp_path / "v.silk", "", {})["error"].startswith("Audio file not found")


def _script(path: Path, body: str) -> Path:
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return path


def test_command_providers_and_local_command(tmp_path: Path, clip: Path) -> None:
    """Real children: the `stt.providers` template and HERMES_LOCAL_STT_COMMAND, neither seeing a credential
    (TS12)."""
    config = ("stt:\n  provider: mine\n  providers:\n    mine:\n      language: fr\n      model: big\n"
              "      command: \"printf '%s|%s|%s|%s' {language} {model} {format} \\\"$OPENAI_API_KEY\\\" > "
              "{output_path}\"\n")
    assert run(tmp_path, clip, config, {"OPENAI_API_KEY": "sk"}) == {
        "success": True, "transcript": "fr|big|txt|", "provider": "mine"}
    stdout = "stt:\n  provider: echoer\n  providers:\n    echoer:\n      command: echo from stdout\n"
    assert run(tmp_path, clip, stdout, {})["transcript"] == "from stdout"
    failing = "stt:\n  provider: bad\n  providers:\n    bad:\n      command: echo oops >&2; exit 3\n"
    assert run(tmp_path, clip, failing, {}) == {"success": False, "transcript": "", "error": (
        "STT command provider 'bad' exited with code 3: stderr: oops"), "provider": "bad"}
    whisper = _script(tmp_path / "whisper-cli", 'echo "local: $3 ${OPENAI_API_KEY:-none}" > "$2/out.txt"\n')
    local = {"HERMES_LOCAL_STT_COMMAND": f"{whisper} {{input_path}} {{output_dir}} {{language}}",
             "OPENAI_API_KEY": "sk"}
    wav = tmp_path / "note.wav"
    wav.write_bytes(b"RIFF....WAVE")
    result = run(tmp_path, wav, "stt:\n  local:\n    language: de-DE\n", local)
    assert result == {"success": True, "transcript": "local: de none", "provider": "local_command"}
    assert os.environ.get("OPENAI_API_KEY") != "sk"   # nothing leaked back into this process either


def test_transcript_shape() -> None:
    assert Transcript(True, "hi", "groq", segments=3).to_dict() == {
        "success": True, "transcript": "hi", "provider": "groq", "segments": 3}
    assert Transcript.failed("none heard", "", no_speech=True).to_dict() == {
        "success": False, "transcript": "", "error": "none heard", "no_speech": True, "provider": ""}


def test_a_home_on_disk_is_a_speech_context(tmp_path: Path, vendor: StandIn, clip: Path) -> None:
    """Outside a tool call (a gateway voice note) the profile's config.yaml is read as it is now."""
    from hermes.core.home import Home
    from hermes.tools.media.stt import HomeSpeech

    vendor.route("POST", "/oa/audio/transcriptions", (200, {"Content-Type": "text/plain"}, b" a voice note \n"))
    home = tmp_path / "home"
    home.mkdir()
    environ = {"PATH": os.environ.get("PATH", ""), "OPENAI_API_KEY": "sk", "HERMES_LOCAL_STT_LANGUAGE": ""}
    (home / "config.yaml").write_text(f"stt:\n  provider: openai\n  openai:\n    base_url: {vendor.url}/oa\n")
    assert transcribe(clip, HomeSpeech.of(Home.at(home), environ)).to_dict() == {
        "success": True, "transcript": "a voice note", "provider": "openai"}
    (home / "config.yaml").write_text("stt:\n  enabled: false\n")
    assert not transcribe(clip, HomeSpeech.of(Home.at(home), environ)).success
