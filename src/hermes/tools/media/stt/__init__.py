"""Speech to text: the voice-message transcription the CLI and gateway call (not a model tool).

- `transcription`: `transcribe(path, ctx)` and `transcribe_local` (installed local backends only).
- `settings`: `Transcript` (the result; `to_dict()` is `main`'s dict), `Speech` (what a call reads; a
  `ToolContext` is one, `HomeSpeech.of(home, environ)` another), `Settings`, provider resolution and models.
- `cloud`: OpenAI-shaped (OpenAI, managed gateway, Groq, DeepInfra), Mistral, xAI, ElevenLabs over HTTP.
- `local`: faster-whisper, the local whisper command, `stt.providers.<name>` command providers.
- `audio`: validation, encodes, `.silk`/`.caf`, the cloud silence trim, upload limits and splitting.
"""

from hermes.tools.media.stt.audio import hallucination, is_reply_echo, stop_phrase
from hermes.tools.media.stt.settings import HomeSpeech, Settings, Speech, Transcript, model_choices, provider
from hermes.tools.media.stt.transcription import transcribe, transcribe_local

__all__ = ["HomeSpeech", "Settings", "Speech", "Transcript", "cache", "hallucination", "is_reply_echo",
           "model_choices", "provider", "stop_phrase", "streaming", "transcribe", "transcribe_local"]
