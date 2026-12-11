"""Speech to text: the voice-message transcription the CLI and gateway call (not a model tool).

- `_transcribe`: `transcribe(path, ctx)` and `transcribe_local` (installed local backends only).
- `_settings`: `Transcript` (the result; `to_dict()` is `main`'s dict), `Speech` (what a call reads; a
  `ToolContext` is one, `HomeSpeech.of(home, environ)` another), `Settings`, provider resolution and models.
- `_cloud`: OpenAI-shaped (OpenAI, managed gateway, Groq, DeepInfra), Mistral, xAI, ElevenLabs over HTTP.
- `_local`: faster-whisper, the local whisper command, `stt.providers.<name>` command providers.
- `_audio`: validation, encodes, `.silk`/`.caf`, the cloud silence trim, upload limits and splitting.
"""

from hermes.tools.media.stt._settings import HomeSpeech, Settings, Speech, Transcript, provider
from hermes.tools.media.stt._transcribe import transcribe, transcribe_local

__all__ = ["HomeSpeech", "Settings", "Speech", "Transcript", "provider", "transcribe", "transcribe_local"]
