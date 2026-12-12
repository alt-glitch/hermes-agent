"""Speech-to-text configuration for `hermes tools`, using the runtime model catalog."""

from hermes.services.setup import current, speech
from hermes.services.setup.changes import Change, DropValue, SetValue
from hermes.services.setup.files import Files
from hermes.services.setup.flow import Ctx, Flow
from hermes.services.setup.wizard import choice, prompt

_PROVIDERS = {
    "local": "Local Whisper (free, on-device, no API key)",
    "openai": "OpenAI (Whisper and GPT transcription)",
    "groq": "Groq (Whisper)",
    "xai": "xAI (Grok Voice Transcribe — OAuth login or API key)",
    "elevenlabs": "ElevenLabs (Scribe)",
    "mistral": "Mistral (Voxtral)",
    "deepinfra": "DeepInfra (live speech model catalog)",
}


def choose(ctx: Ctx, files: Files) -> Flow[None]:
    from hermes.tools.media.stt import model_choices

    now = current.read(files.store, ctx.environ)
    providers = dict(_PROVIDERS)
    if now.value("TOOL_GATEWAY_USER_TOKEN"):
        providers = {"nous": "Nous Subscription (managed OpenAI transcription)", **providers}
    ctx.header("Speech-to-Text", gap=True)
    options = (*providers.values(), f"Keep current ({now.stt})")
    index = yield from choice(ctx, "Select STT provider:", options, len(providers), "stt.provider")
    if index == len(providers):
        return
    selected = tuple(providers)[index]
    if selected == "local":
        if not (yield from speech.install(ctx, "stt-whisper", "faster-whisper",
                                          "The base model downloads about 150 MB on first use.")):
            ctx.info("Keeping the current transcription provider.")
            return
    elif selected != "nous" and not (yield from speech.credentials(ctx, files, now, selected, "STT")):
        ctx.warning("No credentials provided. Keeping the current transcription provider.")
        return
    edits: list[Change] = [SetValue(("stt", "provider"), selected, always=True),
                           SetValue(("stt", "enabled"), True), DropValue(("stt", "use_gateway"))]
    models = model_choices(selected, {**ctx.environ, **files.store.env().raw})
    existing = now.stt_models.get(selected, "")
    if models:
        default = models.index(existing) if existing in models else 0
        idx = yield from choice(ctx, "  Select STT model:", models, default, "stt.model")
        model = models[idx]
    elif selected == "deepinfra":
        model = yield from prompt("DeepInfra transcription model ID", existing, "stt.custom")
    else:
        model = ""
    if model:
        key = "model_id" if selected == "elevenlabs" else "model"
        edits.append(SetValue(("stt", selected, key), model, always=True))
    files.apply(*edits)
    if model:
        ctx.success(f"  STT model set to: {model}")
    ctx.success(f"  STT provider set to: {selected}")
