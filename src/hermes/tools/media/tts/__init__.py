"""Text to speech: the `text_to_speech` tool, and the voice plumbing speech-to-text shares.

- `_tool`: the handler (cleanup, long-form pieces, voice bubbles, delivery under the upload limit), and
  `speak(text, speech) -> Spoken | Unspoken`, the same speech outside a tool call (`voice.speak`).
- `_spoken`: `spoken_text`, the one cleaner every speech path uses; `THINK_TAG_NAMES` (SPK-2).
- `_settings`: the `tts` section and environment read once; `openai_audio`, the one OpenAI audio
  endpoint resolver (SPK-1); `ready`, the availability predicate.
- `_vendors`: cloud vendors over HTTP; `_voices`: the ElevenLabs voice search.
- `_local`: Edge, Piper, KittenTTS, NeuTTS (`_neutts_child` runs it in a child) and command providers.
- `_command`: rendering and running `type: command` providers (TTS and STT).
- `_audio`: ffmpeg, containers, text pieces, delivery packing.
"""

from hermes.tools.media.tts._audio import Tool, find_tool, remove
from hermes.tools.media.tts._command import CommandFailed, render, run_command
from hermes.tools.media.tts._settings import (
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
from hermes.tools.media.tts._spoken import THINK_TAG_NAMES, spoken_text, strip_reasoning
from hermes.tools.media.tts._tool import Spoken, Unspoken, speak, text_to_speech

__all__ = [
    "THINK_TAG_NAMES", "AudioEndpoint", "CommandFailed", "EndpointUnavailable", "Spoken", "Tool", "Unspoken",
    "command_provider",
    "elevenlabs_voices", "env", "find_tool", "named_provider", "openai_audio", "ready", "remove", "render",
    "run_command", "section", "selection", "speak", "spoken_text", "strip_reasoning", "text_to_speech",
]
