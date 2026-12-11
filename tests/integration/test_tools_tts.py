"""text_to_speech against local HTTP stand-ins that record each request: the method, path, headers that
matter and body each vendor receives, the files written (real ffmpeg for Opus and containers), the result
envelope, and the refusals. Also the availability predicate and the ElevenLabs schema render.

`StandIn` and `context` are imported by the STT and differential tests."""

import base64
import json
import os
import shutil
import subprocess
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from email.parser import BytesParser
from email.policy import HTTP
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.tools.media.tts import text_to_speech
from hermes.tools.registry.types import ConversationState, ToolContext

FFMPEG = shutil.which("ffmpeg")
needs_ffmpeg = pytest.mark.skipif(FFMPEG is None, reason="ffmpeg is not on PATH")


@dataclass
class Seen:
    method: str
    path: str
    query: dict[str, list[str]]
    headers: dict[str, str]
    body: bytes

    def json(self) -> Any:
        return json.loads(self.body)

    def form(self) -> dict[str, Any]:
        """Multipart fields; a file part as `(filename, bytes)`."""
        raw = b"Content-Type: " + self.headers["content-type"].encode() + b"\r\n\r\n" + self.body
        message = BytesParser(policy=HTTP).parsebytes(raw)
        out: dict[str, Any] = {}
        for part in message.iter_parts():
            name = part.get_param("name", header="content-disposition")
            data = part.get_payload(decode=True)
            filename = part.get_filename()
            out[str(name)] = (filename, data) if filename else data.decode()
        return out


Reply = tuple[int, Mapping[str, str], bytes]


@dataclass
class StandIn:
    """A vendor on 127.0.0.1: `route(method, path, reply)` answers a path (a `Reply` or a function of the
    request), every request is kept in `seen`."""

    routes: dict[tuple[str, str], Reply | Callable[[Seen], Reply]] = field(default_factory=dict)
    seen: list[Seen] = field(default_factory=list)

    def __enter__(self) -> StandIn:
        stand_in = self

        class Handler(BaseHTTPRequestHandler):
            def _answer(self) -> None:
                parts = urlsplit(self.path)
                size = int(self.headers.get("content-length") or 0)
                seen = Seen(self.command, parts.path, parse_qs(parts.query),
                            {k.lower(): v for k, v in self.headers.items()}, self.rfile.read(size))
                stand_in.seen.append(seen)
                reply = stand_in.routes.get((self.command, parts.path), (404, {}, b'{"error": "no route"}'))
                status, headers, body = reply(seen) if callable(reply) else reply
                self.send_response(status)
                for name, value in {"Content-Type": "application/json", **headers}.items():
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_GET = do_POST = _answer

            def log_message(self, *args: Any) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.server.shutdown()
        self.server.server_close()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def route(self, method: str, path: str, reply: Reply | Callable[[Seen], Reply]) -> None:
        self.routes[(method, path)] = reply


def audio(kind: str, seconds: float = 0.5) -> bytes:
    """A real encoded tone: `mp3`, `ogg` (Opus) or `wav`."""
    assert FFMPEG
    codec = {"mp3": ["-f", "mp3"], "ogg": ["-c:a", "libopus", "-f", "ogg"], "wav": ["-f", "wav"]}[kind]
    done = subprocess.run([FFMPEG, "-v", "error", "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}",
                           *codec, "-"], capture_output=True, check=True)
    return done.stdout


class Packages:
    """A provisioner whose installed set the test names; installing fails."""

    def __init__(self, *installed: str) -> None:
        self.installed = set(installed)

    def available(self, name: str) -> bool:
        return name in self.installed

    def supported(self, name: str) -> bool:
        return True

    def ensure(self, name: str) -> None:
        raise RuntimeError(f"cannot install {name} in a test")


def context(home: Path, config: str = "", env: Mapping[str, str] | None = None, platform: str = "cli",
            packages: Packages | None = None) -> ToolContext:
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.yaml").write_text(config)
    environ = {"PATH": os.environ.get("PATH", ""), "HOME": str(home.parent), "HERMES_HOME": str(home), **(env or {})}
    return ToolContext(home=Home.at(home), cwd=home.parent, environ=environ,
                       config=ConfigStore(home).load(lookup=environ.get), session_id="s", platform=platform,
                       state=ConversationState(), packages=packages or Packages())


def speak(ctx: ToolContext, **args: Any) -> dict[str, Any]:
    return json.loads(text_to_speech(args, ctx))


@pytest.fixture
def vendor():
    with StandIn() as stand_in:
        yield stand_in


@needs_ffmpeg
def test_openai_request_and_result(tmp_path: Path, vendor: StandIn) -> None:
    mp3 = audio("mp3")
    vendor.route("POST", "/v1/audio/speech", (200, {"Content-Type": "audio/mpeg"}, mp3))
    ctx = context(tmp_path / "home", f"tts:\n  provider: openai\n  openai:\n    base_url: {vendor.url}/v1\n"
                                     "    language: de\n", {"OPENAI_API_KEY": "sk-test"})
    result = speak(ctx, text="**Hello** <think>plan</think> there, see https://x.test/a", speed=9,
                   instructions="whisper it")
    sent = vendor.seen[0]
    assert (sent.method, sent.path, sent.headers["authorization"]) == ("POST", "/v1/audio/speech", "Bearer sk-test")
    assert len(sent.headers["x-idempotency-key"]) == 36
    assert sent.json() == {"model": "gpt-4o-mini-tts", "voice": "alloy", "input": "Hello there, see", "speed": 4.0,
                           "instructions": "whisper it", "response_format": "mp3", "lang_code": "de"}
    path = Path(result["file_path"])
    assert path.parent == tmp_path / "home" / "cache" / "audio" and path.name.startswith("tts_")
    assert path.read_bytes() == mp3
    assert result == {"success": True, "file_path": str(path), "file_paths": [str(path)],
                      "media_tag": f"MEDIA:{path}", "provider": "openai", "voice_compatible": False,
                      "chunk_count": 1, "delivery_file_count": 1, "combined_chunks": False,
                      "delivery_profile": {"platform": "default", "max_file_bytes": 10485760,
                                           "target_file_bytes": 8912896}}


@needs_ffmpeg
def test_voice_bubble_platform_gets_opus_and_a_refused_opus_is_repaired(tmp_path: Path, vendor: StandIn) -> None:
    def answer(seen: Seen) -> Reply:
        if seen.json()["response_format"] == "opus":
            return 400, {}, b'{"detail": [{"type": "literal_error", "loc": ["body", "response_format"]}]}'
        return 200, {"Content-Type": "audio/mpeg"}, audio("mp3")
    vendor.route("POST", "/v1/audio/speech", answer)
    ctx = context(tmp_path / "home", f"tts:\n  provider: openai\n  openai:\n    base_url: {vendor.url}/v1\n",
                  {"OPENAI_API_KEY": "sk-test"}, platform="telegram")
    result = speak(ctx, text="A voice note.")
    assert [s.json()["response_format"] for s in vendor.seen] == ["opus", "mp3"]
    assert vendor.seen[0].headers["x-idempotency-key"] != vendor.seen[1].headers["x-idempotency-key"]
    path = Path(result["file_path"])
    assert path.suffix == ".ogg" and path.read_bytes()[:4] == b"OggS"
    assert result["voice_compatible"] is True and result["media_tag"] == f"[[audio_as_voice]]\nMEDIA:{path}"


@needs_ffmpeg
def test_long_text_is_split_and_combined(tmp_path: Path, vendor: StandIn) -> None:
    vendor.route("POST", "/v1/audio/speech", (200, {"Content-Type": "audio/mpeg"}, audio("mp3", 0.3)))
    ctx = context(tmp_path / "home", f"tts:\n  provider: openai\n  openai:\n    base_url: {vendor.url}/v1\n"
                                     "    max_text_length: 40\n", {"OPENAI_API_KEY": "sk-test"})
    text = "One sentence is here. Another sentence follows it. A third one closes the paragraph."
    result = speak(ctx, text=text, output_path="out/speech.mp3")
    inputs = [s.json()["input"] for s in vendor.seen]
    assert inputs == ["One sentence is here.", "Another sentence follows it.", "A third one closes the paragraph."]
    assert result["chunk_count"] == 3 and result["combined_chunks"] is True
    assert result["file_paths"] == [str(tmp_path / "out" / "speech.mp3")]
    assert sorted(p.name for p in (tmp_path / "out").iterdir()) == ["speech.mp3"]


@needs_ffmpeg
def test_elevenlabs_request_voice_override_and_search(tmp_path: Path, vendor: StandIn) -> None:
    vendor.route("POST", "/v1/text-to-speech/Abcdefgh12", (200, {"Content-Type": "audio/mpeg"}, audio("mp3")))
    vendor.route("GET", "/v1/shared-voices", (200, {}, json.dumps({
        "voices": [{"voice_id": "v1", "name": "Grim", "gender": "male", "description": "a  deep\nvoice", "rate": 2,
                    "preview_url": "https://p/1"}], "has_more": True, "total_count": 7}).encode()))
    ctx = context(tmp_path / "home", f"tts:\n  provider: elevenlabs\n  elevenlabs:\n    base_url: {vendor.url}\n",
                  {"ELEVENLABS_API_KEY": "el-key"})
    result = speak(ctx, text="Grr.", voice_id="Abcdefgh12")
    sent = vendor.seen[0]
    assert (sent.path, sent.query, sent.headers["xi-api-key"]) == (
        "/v1/text-to-speech/Abcdefgh12", {"output_format": ["mp3_44100_128"]}, "el-key")
    assert sent.json() == {"text": "Grr.", "model_id": "eleven_multilingual_v2"}
    assert result["provider"] == "elevenlabs"
    assert speak(ctx, text="x", voice_id="../../etc") == {
        "error": "Invalid ElevenLabs voice_id '../../etc': use a voice_id returned by find_voices.", "success": False}
    found = speak(ctx, find_voices={"query": "orc", "gender": "Male", "use_case": "characters_animation"})
    assert vendor.seen[-1].query == {"page_size": ["20"], "gender": ["male"], "search": ["orc"],
                                     "sort": ["usage_character_count_1y"], "use_cases": ["characters_animation"],
                                     "page": ["0"]}
    assert found == {"success": True, "source": "library", "count": 1, "voices": [
        {"voice_id": "v1", "name": "Grim", "gender": "male", "description": "a deep voice", "credit_rate": 2,
         "preview_url": "https://p/1"}], "next_page": "1", "configured_voice_id": "pNInz6obpgDQGcFmaJgB", "total": 7}


@needs_ffmpeg
def test_xai_minimax_mistral_and_gemini_requests(tmp_path: Path, vendor: StandIn) -> None:
    mp3 = audio("mp3")
    pcm = audio("wav")[44:]
    vendor.route("POST", "/xai/tts", (200, {"Content-Type": "audio/mpeg"}, mp3))
    vendor.route("POST", "/v1/t2a_v2", (200, {}, json.dumps({"base_resp": {"status_code": 0},
                                                              "data": {"audio": mp3.hex()}}).encode()))
    vendor.route("POST", "/v1/audio/speech", (200, {}, json.dumps({"audio_data": base64.b64encode(mp3).decode()})
                                               .encode()))
    vendor.route("POST", "/g/v1beta/models/gemini-2.5-flash-preview-tts:generateContent", (200, {}, json.dumps(
        {"candidates": [{"content": {"parts": [{"inlineData": {"data": base64.b64encode(pcm).decode()}}]}}]})
        .encode()))
    env = {"XAI_API_KEY": "xk", "MINIMAX_API_KEY": "mk", "MINIMAX_GROUP_ID": "g1", "MISTRAL_API_KEY": "mi",
           "GEMINI_API_KEY": "gk"}
    configs = {
        "xai": f"    base_url: {vendor.url}/xai\n    speed: 3\n    sample_rate: 44100\n",
        "minimax": f"    base_url: {vendor.url}/v1/t2a_v2\n",
        "mistral": f"    base_url: {vendor.url}\n",
        "gemini": f"    base_url: {vendor.url}/g\n",
    }
    results = {}
    for name, block in configs.items():
        ctx = context(tmp_path / name, f"tts:\n  provider: {name}\n  {name}:\n{block}", env)
        results[name] = speak(ctx, text="Hi there.")
        assert results[name]["success"], results[name]
    xai, minimax, mistral, gemini = vendor.seen
    assert xai.headers["authorization"] == "Bearer xk" and xai.headers["user-agent"].startswith("Hermes-Agent/")
    assert xai.json() == {"text": "Hi there.", "voice_id": "eve", "language": "en",
                          "output_format": {"codec": "mp3", "sample_rate": 44100, "bit_rate": 128000}, "speed": 1.5}
    assert minimax.query == {"GroupId": ["g1"]} and minimax.headers["authorization"] == "Bearer mk"
    assert minimax.json()["voice_setting"]["voice_id"] == "English_expressive_narrator"
    assert mistral.json() == {"model": "voxtral-mini-tts-2603", "input": "Hi there.",
                              "voice_id": "c69964a6-ab8b-4f8a-9465-ec0925096ec8", "response_format": "mp3",
                              "stream": False}
    assert gemini.headers["x-goog-api-key"] == "gk" and "x-goog-api-client" not in gemini.headers
    assert gemini.json()["generationConfig"]["speechConfig"] == {"voiceConfig": {"prebuiltVoiceConfig": {
        "voiceName": "Kore"}}}
    assert Path(results["gemini"]["file_path"]).read_bytes()[:3] in (b"ID3", b"\xff\xfb", b"\xff\xf3")


def test_vendor_failures_keep_mains_wording(tmp_path: Path, vendor: StandIn) -> None:
    vendor.route("POST", "/v1/t2a_v2", (200, {}, b'{"base_resp": {"status_code": 1004, "status_msg": "bad key"}}'))
    vendor.route("POST", "/g/v1beta/models/m:generateContent", (403, {}, b'{"error": {"message": "denied"}}'))
    vendor.route("POST", "/v1/audio/speech", (401, {}, b'{"error": {"message": "Incorrect API key"}}'))
    minimax = context(tmp_path / "m", f"tts:\n  provider: minimax\n  minimax:\n    base_url: {vendor.url}/v1/t2a_v2\n",
                      {"MINIMAX_API_KEY": "k"})
    assert speak(minimax, text="x.") == {"error": "TTS chunk 1 failed (minimax): TTS generation failed (minimax): "
                                                  "MiniMax TTS API error (code 1004): bad key", "success": False}
    gemini = context(tmp_path / "g", f"tts:\n  provider: gemini\n  gemini:\n    base_url: {vendor.url}/g\n"
                                     "    model: m\n", {"GOOGLE_API_KEY": "k"})
    assert "Gemini TTS API error (HTTP 403): denied" in speak(gemini, text="x.")["error"]
    openai = context(tmp_path / "o", f"tts:\n  provider: openai\n  openai:\n    base_url: {vendor.url}/v1\n",
                     {"OPENAI_API_KEY": "k"})
    assert speak(openai, text="x.")["error"] == ("TTS chunk 1 failed (openai): TTS generation failed (openai): Error "
                                                 "code: 401 - {'error': {'message': 'Incorrect API key'}}")
    keyless = context(tmp_path / "k", "tts:\n  provider: openai\n")
    assert speak(keyless, text="x.")["error"] == (
        "TTS chunk 1 failed (openai): TTS configuration error (openai): tts is configured to use openai (set via "
        "hermes tools), but neither tts.openai.api_key in config nor VOICE_TOOLS_OPENAI_KEY/OPENAI_API_KEY is set. "
        "Run 'hermes tools' to change it.")


def test_refusals(tmp_path: Path) -> None:
    ctx = context(tmp_path / "home", "tts:\n  provider: piper\n")
    assert speak(ctx, text="  ") == {"error": "Text is required", "success": False}
    assert speak(ctx, text="```\ncode only\n```") == {"error": "Text is empty after TTS cleanup", "success": False}
    assert speak(ctx, text="hi", output_path="a/../b.mp3") == {"success": False, "error": (
        "output_path contains '..' traversal component: a/../b.mp3. Use an absolute path or one relative to the "
        "current directory without '..'.")}
    assert speak(ctx, text="hi", output_path="x\nMEDIA:/etc/passwd")["error"].startswith("output_path contains control")
    assert speak(ctx, text="hi", output_path="MEDIA:/tmp/x.mp3")["error"] == (
        "output_path must not contain a media directive (MEDIA:<path>)")
    assert "protected credential or system path" in speak(ctx, text="hi", output_path="/etc/x.mp3")["error"]
    assert "protected credential" in speak(ctx, text="hi", output_path=str(tmp_path / ".ssh" / "v.mp3"))["error"]
    assert speak(ctx, text="hi") == {"error": "TTS chunk 1 failed (piper): Piper provider selected but 'piper-tts' "
                                              "package not installed. Run 'hermes tools' and select Piper under TTS.",
                                     "success": False}
    edge = context(tmp_path / "edge", "tts:\n  provider: mystery\n")
    assert speak(edge, text="hi")["error"] == (
        "TTS chunk 1 failed (mystery): No TTS provider available. Enable Edge TTS with: hermes pm install --extra "
        "edge-tts or run 'hermes setup tts' and choose NeuTTS for local synthesis.")
    assert speak(edge, find_voices={"query": "x"}) == {"error": "find_voices needs tts.provider: elevenlabs",
                                                       "success": False}


def test_command_provider_runs_without_hermes_credentials(tmp_path: Path) -> None:
    """TS12: the child gets the allowlisted environment; a Hermes credential is refused even when granted."""
    config = ("tts:\n  provider: mine\n  providers:\n    mine:\n      type: command\n      format: wav\n"
              "      voice_compatible: true\n      env_passthrough: [OPENAI_API_KEY, MY_FLAG]\n"
              "      command: \"cat {input_path} > {output_path}; env >> {output_path}\"\n")
    ctx = context(tmp_path / "home", config, {"OPENAI_API_KEY": "sk-secret", "MY_FLAG": "on",
                                              "ANTHROPIC_AUTH_TOKEN": "tok"})
    result = speak(ctx, text="Hello `$(touch pwned)` world.", output_path="spoken.mp3")
    out = Path(result["file_path"])
    written = out.read_text()
    assert out.name == "spoken.wav" and written.startswith("Hello $(touch pwned) world.")
    assert "MY_FLAG=on" in written and "sk-secret" not in written and "ANTHROPIC_AUTH_TOKEN" not in written
    assert not (tmp_path / "pwned").exists()
    # Opted in to voice delivery, but the "audio" here is text, so the Opus conversion fails: a document.
    assert result["provider"] == "mine" and result["voice_compatible"] is False
    slow = context(tmp_path / "slow", "tts:\n  provider: slow\n  providers:\n    slow:\n      timeout: 0.5\n"
                                      "      command: sleep 5\n")
    assert speak(slow, text="x.")["error"] == ("TTS chunk 1 failed (slow): TTS generation failed (slow): TTS "
                                               "provider 'slow' timed out after 0.5s")


def test_availability_and_render(tmp_path: Path) -> None:
    from hermes.tools.registry.types import SurfaceContext
    from hermes.tools.specs import RenderContext, family_schemas
    from hermes.tools.specs.media import render_text_to_speech, tts_available

    def surface(config: str, env: dict[str, str], *installed: str) -> SurfaceContext:
        ctx = context(tmp_path / "home", config, env)
        return SurfaceContext("cli", "m", "p", False, ctx.config, ctx.environ, packages=Packages(*installed))
    cases = [("tts:\n  provider: openai\n", {}, (), False), ("tts:\n  provider: openai\n", {"OPENAI_API_KEY": "k"}, (),
             True), ("tts:\n  provider: nous\n", {"TOOL_GATEWAY_USER_TOKEN": "t"}, (), True),
             ("tts:\n  provider: openai\n  openai:\n    base_url: http://127.0.0.1:9/v1\n", {}, (), True),
             ("tts:\n  provider: elevenlabs\n", {}, (), False), ("tts:\n  provider: elevenlabs\n",
             {"ELEVENLABS_API_KEY": "k"}, (), True), ("tts:\n  provider: piper\n", {}, (), False),
             ("tts:\n  provider: piper\n", {}, ("piper",), True), ("tts:\n  provider: minimax\n",
             {"MINIMAX_CN_API_KEY": "k"}, (), True), ("tts:\n  provider: xyz\n", {}, (), False),
             ("tts:\n  provider: edge\n", {"HERMES_DISABLE_LAZY_INSTALLS": "1"}, (), False),
             ("tts:\n  provider: edge\n", {}, (), True)]
    assert [tts_available(surface(c, e, *i)) for c, e, i, _ in cases] == [want for *_, want in cases]
    schema = family_schemas("media")["text_to_speech"]
    plain = render_text_to_speech(schema, RenderContext(surface("", {}), frozenset()))
    assert "voice_id" not in plain["parameters"]["properties"] and plain["description"] == schema["description"]
    eleven = render_text_to_speech(schema, RenderContext(surface("tts:\n  provider: elevenlabs\n", {}), frozenset()))
    assert list(eleven["parameters"]["properties"])[-2:] == ["voice_id", "find_voices"]
    assert eleven["parameters"]["required"] == [] and "pick a voice per call" in eleven["description"]


@needs_ffmpeg
def test_nous_selection_uses_the_managed_gateway_only(tmp_path: Path, vendor: StandIn) -> None:
    """`provider: nous` speaks through the gateway with the gateway token (never OPENAI_API_KEY), and a model
    the gateway does not price falls back to gpt-4o-mini-tts."""
    vendor.route("POST", "/v1/audio/speech", (200, {"Content-Type": "audio/mpeg"}, audio("mp3")))
    ctx = context(tmp_path / "home", "tts:\n  provider: nous\n  openai:\n    model: gpt-4o-tts-large\n",
                  {"OPENAI_API_KEY": "sk-direct", "TOOL_GATEWAY_USER_TOKEN": "nous-tok",
                   "OPENAI_AUDIO_GATEWAY_URL": vendor.url})
    assert speak(ctx, text="Hi.")["provider"] == "openai"
    sent = vendor.seen[0]
    assert sent.headers["authorization"] == "Bearer nous-tok" and sent.json()["model"] == "gpt-4o-mini-tts"
    gone = context(tmp_path / "gone", "tts:\n  provider: nous\n", {"OPENAI_API_KEY": "sk-direct"})
    assert speak(gone, text="Hi.")["error"].endswith(
        "tts is configured to use nous (set via hermes tools), but the Nous Tool Gateway is not available (not "
        "entitled or unreachable). Run 'hermes tools' to change it.")


@needs_ffmpeg
def test_host_speech_outside_a_tool_call(tmp_path: Path, vendor: StandIn) -> None:
    """`speak(text, HomeSpeech)` (rpc `voice.speak`, `main`'s desktop `/api/audio/speak`): the profile's provider
    as configured on disk, the tool's cleanup, a file under the audio cache; a refusal is `Unspoken` with the
    tool's words."""
    from hermes.tools.media.stt import HomeSpeech
    from hermes.tools.media.tts import Spoken, Unspoken
    from hermes.tools.media.tts import speak as host_speak

    mp3 = audio("mp3")
    vendor.route("POST", "/v1/audio/speech", (200, {"Content-Type": "audio/mpeg"}, mp3))
    home = tmp_path / "home"
    home.mkdir()
    (home / "config.yaml").write_text(f"tts:\n  provider: openai\n  openai:\n    base_url: {vendor.url}/v1\n")
    speech = HomeSpeech.of(Home.at(home), {"PATH": os.environ.get("PATH", ""), "OPENAI_API_KEY": "sk-test"})
    spoken = host_speak("**Hello** <think>plan</think> there", speech)
    assert isinstance(spoken, Spoken), spoken
    assert vendor.seen[0].json()["input"] == "Hello there"
    path = Path(spoken.files[0])
    assert path.parent == home / "cache" / "audio" and path.read_bytes() == mp3 and spoken.provider == "openai"
    assert host_speak("  ", speech) == Unspoken("Text is required")
    assert host_speak("<think>only thoughts</think>", speech) == Unspoken("Text is empty after TTS cleanup")
