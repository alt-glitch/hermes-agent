"""Speech to text: the voice-message transcription the CLI and gateway call (not a model tool).

- `transcription`: `transcribe(path, ctx)` and `transcribe_local` (installed local backends only).
- `settings`: `Transcript` (the result; `to_dict()` is `main`'s dict), `Speech` (what a call reads; a
  `ToolContext` is one, `HomeSpeech.of(home, environ)` another), `Settings`, provider resolution and models.
- `cloud`: OpenAI-shaped (OpenAI, managed gateway, Groq, DeepInfra), Mistral, xAI, ElevenLabs over HTTP.
- `local`: faster-whisper, the local whisper command, `stt.providers.<name>` command providers.
- `audio`: validation, encodes, `.silk`/`.caf`, the cloud silence trim, upload limits and splitting.
- `streaming`: `open_stream(ctx)`, a `LiveTranscription` (feed PCM, partials, the final `Transcript`, close) for
  voice mode's live transcript (`stt.streaming`); `WIRES` is the table of providers that stream.
- `wires`: the OpenAI Realtime, xAI and ElevenLabs realtime websocket protocols as typed events.
- `resample`: a chunked 16-bit PCM rate converter.
"""

from hermes.tools.media.stt.settings import HomeSpeech, Settings, Speech, Transcript, provider
from hermes.tools.media.stt.streaming import WIRES, LiveTranscription, Phase, open_stream, streaming_available
from hermes.tools.media.stt.transcription import transcribe, transcribe_local

__all__ = ["WIRES", "HomeSpeech", "LiveTranscription", "Phase", "Settings", "Speech", "Transcript", "open_stream",
           "provider", "streaming_available", "transcribe", "transcribe_local"]
