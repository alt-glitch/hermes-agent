"""Full-duplex voice transport setup. The profile supplies the key and persona and
negotiates an SDP answer. Media flows between the renderer and the voice service.
A delegation then travels through the ordinary turn and approval path."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from hermes.core.config.views import VoiceSection
from hermes.core.endpoint import Endpoint
from hermes.core.json import JsonObject, JsonValue
from hermes.core.secret import Secret
from hermes.model import AuthStore
from hermes.model.credentials import credential_for
from hermes.rpc import methods as m
from hermes.rpc import voice_types as vt
from hermes.rpc.handlers import config_files
from hermes.rpc.server import Call, Fail
from hermes.tools.media.stt import HomeSpeech
from hermes.tools.media.tts import account_voices, spoken_text, strip_reasoning
from hermes.tools.net import Http, HttpError, TooLarge

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.rpc.assembly import Services

_PERSONA = """You are Hermes, a friendly voice assistant. Be concise and unhurried. Listen when interrupted.

Delegation policy
Hermes is the agent with the tools, memory and reasoning. Delegate requests for work, facts, research,
calculations and corrections to that agent. Wait for its answer before reporting results. Clarify ambiguous
requests, greet the user and repeat previous results yourself. Acknowledge progress briefly and naturally."""
_OPENAI = Endpoint.parse("https://api.openai.com/v1")
_MAX_SDP = 512 * 1024


def check_owner(call: Call[Services]) -> None:
    """Recheck before a provider operation and before returning any audio or transcript."""
    if problem := call.services.profile_owner.problem():
        raise Fail("conflict", problem)
    if call.connection.closed:
        raise Fail("conflict", "The voice client disconnected.")


def context(home: Home) -> HomeSpeech:
    """Resolve providers and optional engines from the speaking profile on every request."""
    return HomeSpeech.of(home, config_files.environ(home))


@dataclass(frozen=True, slots=True)
class _Live:
    status: vt.LiveVoiceStatus
    endpoint: Endpoint
    key: Secret
    instructions: str


def _resolve(home: Home, environ: dict[str, str]) -> _Live:
    """As for STT and TTS, prefer the explicit voice key. A custom origin must have
    its own key. The managed audio proxy does not implement the live API."""
    config = config_files.store(home).load(lookup=environ.get)
    settings = config.view(VoiceSection)
    mode = settings.voice_chat_mode.strip().lower().replace("_", "-")
    live = settings.gpt_live
    # The documented model, voice and instructions have typed fields. Profile-specific
    # endpoints and credentials are optional extensions of the same section.
    base = str(live.unknown.get("base_url") or "").strip() or _OPENAI.url
    try:
        endpoint = Endpoint.parse(base)
    except ValueError:
        raise Fail("invalid_params", "Check voice.gpt_live.base_url") from None
    if endpoint.query or endpoint.userinfo or not (endpoint.scheme == "https" or
                                                  (endpoint.scheme == "http" and endpoint.is_loopback)):
        raise Fail("invalid_params", "Use an HTTPS voice endpoint or a local HTTP server")
    explicit = str(live.unknown.get("api_key") or "").strip()
    key = Secret(explicit if not explicit.startswith("${") else "")
    if not key and endpoint.origin == _OPENAI.origin:
        for name in ("VOICE_TOOLS_OPENAI_KEY", "OPENAI_API_KEY"):
            if key := Secret(environ.get(name, "").strip()):
                break
        if not key and (held := credential_for(AuthStore.at(home.path), "openai", endpoint, environ)):
            key = held.secret
    status = vt.LiveVoiceStatus(mode="gpt-live" if mode in ("gpt-live", "gptlive", "live") else "chained",
                                available=bool(key), model=live.model.strip() or "gpt-live-1",
                                voice=live.voice.strip() or "marin")
    return _Live(status, endpoint, key, f"{_PERSONA}\n\n{live.instructions.strip()}".rstrip())


def elevenlabs_voices(call: Call[Services], params: m.Empty) -> vt.ElevenLabsVoices:
    """The profile's ElevenLabs key (its .env, else the environment) asks for the account's voices."""
    home = call.services.home
    environ = config_files.environ(home)
    if not (key := environ.get("ELEVENLABS_API_KEY", "").strip()):
        return vt.ElevenLabsVoices(available=False, voices=(), error="")
    tts = config_files.read(home).user.get("tts")
    own = tts.get("elevenlabs") if isinstance(tts, dict) else None
    base_url = own.get("base_url") if isinstance(own, dict) else None
    found = account_voices(base_url if isinstance(base_url, str) else "", key, environ)
    check_owner(call)
    return vt.ElevenLabsVoices(available=not found.refused, error=found.refused,
                               voices=tuple(vt.ElevenLabsVoice(voice_id=i, label=label) for i, label in found.voices))


def render(call: Call[Services], params: m.Speak) -> m.Transcription:
    """Apply the same reasoning, code and Markdown cleanup used by voice.speak to live commentary."""
    check_owner(call)
    return m.Transcription(text=spoken_text(params.text))


def status(call: Call[Services], params: m.Empty) -> vt.LiveVoiceStatus:
    check_owner(call)
    home = call.services.home
    available = _resolve(home, config_files.environ(home)).status
    check_owner(call)
    return available


def _history(items: tuple[vt.LiveVoiceMessage, ...]) -> list[JsonValue]:
    """Bound context to the most recent visible exchanges, in order."""
    history: list[JsonValue] = []
    budget = 6000
    for item in reversed(items[-24:]):
        visible = strip_reasoning(item.text) if item.role == "assistant" else item.text
        text = " ".join(visible.split())[:1200]
        if not text:
            continue
        if len(text) > budget:
            break
        budget -= len(text)
        part = "output_text" if item.role == "assistant" else "input_text"
        history.append({"type": "message", "role": item.role, "content": [{"type": part, "text": text}]})
    return history[::-1]


def session(call: Call[Services], params: vt.LiveVoiceOffer) -> vt.LiveVoiceAnswer:
    if not params.sdp.startswith("v=0") or len(params.sdp) > _MAX_SDP:
        raise Fail("invalid_params", "Invalid live voice SDP offer", path="$.sdp")
    check_owner(call)
    home = call.services.home
    environ = config_files.environ(home)
    live = _resolve(home, environ)
    if not live.key:
        raise Fail("unsupported", "GPT-Live needs an OpenAI API key or voice.gpt_live.api_key for a custom server")
    session: JsonObject = {"model": live.status.model, "audio": {"output": {"voice": live.status.voice}},
                           "instructions": live.instructions, "delegation": {"type": "client"}}
    if history := _history(params.history):
        session["input"] = history
    body = {"session": session, "transport": {"type": "webrtc", "sdp": params.sdp}}
    check_owner(call)
    try:
        reply = Http(environ).post(f"{live.endpoint.url}/live/sessions", json_body=body,
                                   headers={"Authorization": f"Bearer {live.key.reveal()}"},
                                   redirects=0, max_bytes=2 * _MAX_SDP).json()
    except HttpError as error:
        # Neither vendor bodies nor headers belong in errors (some echo the request).
        raise Fail("internal", f"GPT-Live session creation failed (HTTP {error.status})") from None
    except (ValueError, OSError, TooLarge):
        raise Fail("internal", "Could not open a GPT-Live session") from None
    check_owner(call)
    transport = reply.get("transport") if isinstance(reply, dict) else None
    if isinstance(transport, dict) and transport.get("type") == "webrtc":
        sdp = transport.get("sdp")
        if isinstance(sdp, str) and sdp.startswith("v=0") and len(sdp) <= _MAX_SDP:
            return vt.LiveVoiceAnswer(sdp=sdp)
    raise Fail("internal", "GPT-Live did not return a WebRTC answer")
