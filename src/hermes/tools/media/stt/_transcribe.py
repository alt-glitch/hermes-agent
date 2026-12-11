"""`transcribe`: validate the file, prepare it (`.silk`, `.caf`, a silence trim before a cloud upload), pick the
provider, fit the upload limit, and dispatch: built-in > `stt.providers.<name>` command > none."""
from __future__ import annotations

import os
import shutil
import tempfile
from collections.abc import MutableMapping
from contextlib import ExitStack
from pathlib import Path
from typing import Any, cast

from hermes.tools.media.stt import _audio
from hermes.tools.media.stt._cloud import CLOUD, Job
from hermes.tools.media.stt._local import command_provider, faster_whisper, whisper_command
from hermes.tools.media.stt._settings import (
    BUILTINS,
    LOCAL_COMMAND_ENV,
    Settings,
    Speech,
    Transcript,
    local_command,
    local_model,
    model_for,
    provider,
)
from hermes.tools.media.tts import EndpointUnavailable, find_tool
from hermes.tools.media.tts import command_provider as declared_command

# Whisper-family models read only the last ~224 tokens of a prompt; the newest hints are kept.
_PROMPT_CAP = 224 * 4
_PROMPT_CAPPED = frozenset({"local", "openai", "groq", "deepinfra"})
_NOTHING_CONFIGURED = (
    "No STT provider available. Install faster-whisper for free local transcription, configure "
    f"{LOCAL_COMMAND_ENV} or install a local whisper CLI, set GROQ_API_KEY for free Groq Whisper, set "
    "MISTRAL_API_KEY for Mistral Voxtral Transcribe, configure xAI OAuth or set XAI_API_KEY for xAI Grok STT, set "
    "ELEVENLABS_API_KEY for ElevenLabs Scribe, or set VOICE_TOOLS_OPENAI_KEY or OPENAI_API_KEY for the OpenAI "
    "Whisper API.")


def _blocked(path: str, ctx: Speech) -> Transcript | None:
    """A credential store (auth.json, .env, tokens) is never sent to a transcriber."""
    from hermes.tools.files import paths

    try:
        resolved = Path(path).resolve()
    except OSError:
        return None
    reason = paths.read_block_error(path, resolved, cast(Any, ctx))
    return Transcript.failed(reason) if reason else None


def transcribe(path: str | os.PathLike[str], ctx: Speech, *, model: str | None = None,
               models: MutableMapping[str, Any] | None = None) -> Transcript:
    """Transcribe the audio file at *path* with the profile's configured provider.

    *model* overrides the configured model; *models* is a dict the caller keeps to reuse a loaded local
    model between calls (clear it to unload). Never raises for a provider failure: the `Transcript` says."""
    path = os.fspath(path)
    if refused := _blocked(path, ctx):
        return refused
    if refused := _audio.check_source(path, cap=Path(path).suffix.lower() == ".silk"):
        return refused
    settings = Settings.of(ctx)
    prepared, scratch, refused = _audio.silk_to_wav(path, settings)
    if refused or prepared is None:
        return refused or Transcript.failed("Audio preprocessing did not produce a file for transcription.")
    try:
        return _audio.check_audio(prepared) or _prepared(prepared, settings, ctx, model, models)
    finally:
        if scratch:
            shutil.rmtree(scratch, ignore_errors=True)


def _prepared(path: str, settings: Settings, ctx: Speech, model: str | None,
              models: MutableMapping[str, Any] | None) -> Transcript:
    if not settings.enabled:
        return Transcript.failed("STT is disabled in config.yaml (stt.enabled: false).")
    name = provider(settings)
    remote = name not in ("local", "local_command")
    ffmpeg = find_tool("ffmpeg", settings.environ, ctx.cancel)
    ffprobe = find_tool("ffprobe", settings.environ, ctx.cancel)
    with ExitStack() as cleanup:
        if remote and Path(path).suffix.lower() == ".caf":
            work = cleanup.enter_context(tempfile.TemporaryDirectory(prefix="hermes-caf-", ignore_cleanup_errors=True))
            if (converted := _audio.caf_to_wav(path, work, ffmpeg, ctx.cancel, dict(settings.environ))) is None:
                return Transcript.failed("CAF audio could not be converted to WAV.")
            path = converted
        if name in CLOUD and (trimmed := _audio.trim_silence(path, settings, ffmpeg, ffprobe)):
            cleanup.callback(shutil.rmtree, os.path.dirname(trimmed), ignore_errors=True)
            path = trimmed
        prompt = settings.stt.get("prompt")
        prompt = prompt if isinstance(prompt, str) and prompt.strip() else None
        if prompt and name in _PROMPT_CAPPED and len(prompt) > _PROMPT_CAP:
            prompt = prompt[-_PROMPT_CAP:]

        def send(piece: str) -> Transcript:
            return _route(piece, name, settings, ctx, model, prompt, ffmpeg, models)
        if remote:
            limit = _audio.upload_limit(name, model_for(name, settings, model) if name in BUILTINS else model)
            if _audio.over_limit(path, limit, ffprobe):
                return _audio.oversized(path, limit, send, ffmpeg, ffprobe)
        return send(path)
    raise AssertionError("unreachable")


def _route(path: str, name: str, settings: Settings, ctx: Speech, model: str | None, prompt: str | None,
           ffmpeg: Any, models: MutableMapping[str, Any] | None) -> Transcript:
    if name in BUILTINS:
        job = Job(settings, path, model_for(name, settings, model), prompt, ctx.cancel, ffmpeg)
        if name == "local":
            return faster_whisper(job, models)
        if name == "local_command":
            return whisper_command(job)
        return CLOUD[name](job)
    if (entry := declared_command(settings.stt, name, BUILTINS | {"none"})) is not None:
        job = Job(settings, path, model or "", prompt, ctx.cancel, ffmpeg)
        return command_provider(job, name, entry, model)
    return _nobody(name, settings)


def _nobody(name: str, settings: Settings) -> Transcript:
    """Nothing claimed *name*: an unknown explicit name, the reason an explicit openai cannot run, or the
    setup hint for every provider."""
    key = str(name or "").strip().lower()
    if "provider" in settings.stt and key and key not in BUILTINS and key != "none":
        return Transcript.failed(
            f"stt.provider='{key}' is set but no built-in, command, or plugin provider registered that name. Run "
            "`hermes plugins list` to see installed STT plugins, or configure a command provider under "
            f"`stt.providers.{key}.command`.", key, error_type="provider_not_registered")
    if key == "none" and str(settings.stt.get("provider") or "") == "openai":
        try:
            settings.openai_endpoint()
        except EndpointUnavailable as error:
            return Transcript.failed(str(error))
    return Transcript.failed(_NOTHING_CONFIGURED)


def transcribe_local(path: str | os.PathLike[str], ctx: Speech, *, model: str | None = None,
                     models: MutableMapping[str, Any] | None = None) -> Transcript:
    """An installed local backend only, whatever is configured: recovery after the configured provider
    failed. Never installs and never reaches a cloud."""
    path = os.fspath(path)
    if refused := _audio.check_audio(path):
        return refused
    settings = Settings.of(ctx)
    chosen = local_model(model or settings.own("local").get("model", "base"))
    job = Job(settings, path, chosen, None, ctx.cancel, find_tool("ffmpeg", settings.environ, ctx.cancel))
    if settings.faster_whisper:
        return faster_whisper(job, models)
    if local_command(settings):
        return whisper_command(job)
    return Transcript.failed("No installed local STT backend is available.", "local")
