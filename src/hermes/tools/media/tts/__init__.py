"""Text to speech: the `text_to_speech` tool, and the voice plumbing speech-to-text shares.

- `handler`: the handler (cleanup, long-form pieces, voice bubbles, delivery under the upload limit).
- `spoken`: `spoken_text`, the one cleaner every speech path uses; `THINK_TAG_NAMES` (SPK-2).
- `settings`: the `tts` section and environment read once; `openai_audio`, the one OpenAI audio
  endpoint resolver (SPK-1); `ready`, the availability predicate.
- `vendors`: cloud vendors over HTTP; `voices`: the ElevenLabs voice search.
- `local`: Edge, Piper, KittenTTS, NeuTTS (`neutts_child` runs it in a child) and command providers.
- `command_providers`: rendering and running `type: command` providers (TTS and STT).
- `audio`: ffmpeg, containers, text pieces, delivery packing.
"""

from hermes.tools.media.tts.audio import Tool, find_tool, remove
from hermes.tools.media.tts.command_providers import CommandFailed, render, run_command
from hermes.tools.media.tts.handler import Clip, SynthesisError, speech_clips, text_to_speech, voice_files
from hermes.tools.media.tts.settings import (
    AudioEndpoint,
    EndpointUnavailable,
    command_provider,
    elevenlabs_voices,
    env,
    named_provider,
    openai_audio,
    ready,
    section,
    selection,
)
from hermes.tools.media.tts.spoken import THINK_TAG_NAMES, spoken_text, strip_reasoning
from hermes.tools.media.tts.voices import AccountVoices, account_voices

__all__ = [
    "THINK_TAG_NAMES",
    "AccountVoices",
    "AudioEndpoint",
    "Clip",
    "CommandFailed",
    "EndpointUnavailable",
    "SynthesisError",
    "Tool",
    "account_voices",
    "command_provider",
    "elevenlabs_voices",
    "env",
    "find_tool",
    "named_provider",
    "openai_audio",
    "ready",
    "remove",
    "render",
    "run_command",
    "section",
    "selection",
    "speech_clips",
    "spoken_text",
    "strip_reasoning",
    "text_to_speech",
    "voice_files",
]
