"""The `hermes setup tts` section and the tools menu's speech provider picker."""

from hermes.services.setup import current, speech
from hermes.services.setup.changes import Change, DropValue, SetValue
from hermes.services.setup.files import Files
from hermes.services.setup.flow import Ctx, Flow
from hermes.services.setup.wizard import choice, prompt

_PROVIDERS = {
    "edge": "Edge TTS (free, cloud-based, no setup needed)",
    "elevenlabs": "ElevenLabs (premium quality, needs API key)",
    "openai": "OpenAI TTS (good quality, needs API key)",
    "xai": "xAI TTS (Grok voices — OAuth login or API key)",
    "minimax": "MiniMax TTS (high quality with voice cloning, needs API key)",
    "mistral": "Mistral Voxtral TTS (multilingual, native Opus, needs API key)",
    "gemini": "Google Gemini TTS (30 prebuilt voices, prompt-controllable, needs API key)",
    "neutts": "NeuTTS (local on-device, free, ~300MB model download)",
    "kittentts": "KittenTTS (local on-device, free, lightweight ~25-80MB ONNX)",
    "piper": "Piper (local neural TTS, 44 languages)",
    "deepinfra": "DeepInfra (cloud voices, needs API key)",
}
_EDGE = {
    "en-US-AriaNeural": "English (US) — Aria",
    "zh-CN-XiaoxiaoNeural": "Chinese (Simplified) — Xiaoxiao",
    "zh-TW-HsiaoChenNeural": "Chinese (Traditional) — HsiaoChen",
    "zh-HK-HiuMaanNeural": "Chinese (Hong Kong) — HiuMaan",
}
_LOCAL = {
    "neutts": "NeuTTS needs espeak-ng and downloads a model of about 300 MB on first use.",
    "kittentts": "KittenTTS downloads a 25-80 MB model on first use.",
    "piper": "Piper voices use about 20-90 MB each.",
}


def _label(name: str) -> str:
    return "Nous Subscription" if name == "nous" else _PROVIDERS.get(name, name).partition(" (")[0]


def _edge(ctx: Ctx, voice: str) -> Flow[str]:
    """Pick an Edge voice (`tts.edge.voice`), starting at the configured *voice*."""
    voices = _EDGE if voice in _EDGE else {voice: f"Current voice — {voice}", **_EDGE}
    hint = "Choose a voice matching the language you want to speak."
    ctx.info(hint)
    labels = (*voices.values(), "Other voice (enter voice ID)")
    index = yield from choice(ctx, "Select Edge TTS voice:", labels, tuple(voices).index(voice),
                              "tts.edge.voice", hint)
    if index == len(voices):
        return (yield from prompt("Edge TTS voice ID", voice, "tts.edge.custom"))
    return tuple(voices)[index]


def choose(ctx: Ctx, files: Files) -> Flow[None]:
    now = current.read(files.store, ctx.environ)
    ctx.header("Text-to-Speech Provider (optional)", gap=True)
    ctx.info(f"Current: {_label(now.tts)}", None)
    providers = _PROVIDERS
    if now.value("TOOL_GATEWAY_USER_TOKEN"):
        providers = {"nous": "Nous Subscription (managed OpenAI TTS, billed to your subscription)", **providers}
    options = (*providers.values(), f"Keep current ({_label(now.tts)})")
    picked = yield from choice(ctx, "Select TTS provider:", options, len(providers), "tts.provider")
    if picked == len(providers):
        return
    selected = tuple(providers)[picked]
    if selected == "nous":
        ctx.info("OpenAI TTS will use the managed Nous gateway and bill to your subscription.")
    elif selected in _LOCAL:
        if not (yield from speech.install(ctx, selected, _label(selected), _LOCAL[selected])):
            ctx.warning(f"{_label(selected)} installation incomplete. Falling back to Edge TTS.")
            selected = "edge"
    elif selected != "edge" and not (yield from speech.credentials(ctx, files, now, selected, "TTS")):
        ctx.warning("No credentials provided. Falling back to Edge TTS.")
        selected = "edge"
    edits: list[Change] = [SetValue(("tts", "provider"), selected), DropValue(("tts", "use_gateway"))]
    if selected == "edge":
        voice = yield from _edge(ctx, now.edge_voice)
        edits.append(SetValue(("tts", "edge", "voice"), voice))
    elif selected == "xai":
        voice = yield from prompt("xAI voice_id (Enter for 'eve', or paste a custom voice ID)", "", "tts.xai.voice")
        if voice:
            edits.append(SetValue(("tts", "xai", "voice_id"), voice))
            ctx.success(f"xAI voice_id set to: {voice}")
    files.apply(*edits)
    ctx.success(f"TTS provider set to: {_label(selected)}")
