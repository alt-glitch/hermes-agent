# tools-speech (helper of the tools lead; branch rw/tools-speech)

## The family, restated

Speech is two directions and one live stream. Text to speech: the model's `text_to_speech` tool (and the
gateway's auto-voice) turns cleaned text into an audio file (mp3, or Opus for voice-bubble platforms) through
the configured `tts.provider`: hosted (OpenAI, xAI, MiniMax, Gemini, DeepInfra, ElevenLabs, Mistral), the
free Edge websocket, local engines (KittenTTS, Piper, NeuTTS) or a user `type: command`. Speech to text: a
voice note or recording becomes a transcript (`stt.provider`: faster-whisper, a whisper CLI, Groq, OpenAI,
Mistral, xAI, ElevenLabs, DeepInfra, command). Live (`stt.streaming: true`): voice mode feeds microphone PCM
while the user talks, shows partial text, takes the final transcript at the end of speech, and falls back to
the recorded file on any failure. Inputs: text or an audio file or PCM chunks, the `tts`/`stt` config, keys
from the environment. Outputs: a result envelope the model or gateway reads (JSON / `Transcript`), files.
Must never: put a Hermes credential in a command provider's environment; leave audio or scratch files
behind; hang on a stuck provider (every network step bounded, the live final within 20 s); leave a live
stream or its threads open after `close()`.

References read: websockets' own sync client/server (lifecycle, close handshake bounds); pydantic-ai's
`StreamedResponse` (a stream object with a lifecycle state and a separate final result: took the split of
partial events from the final value, rejected its async iterator since the producer is a mic callback);
anyio's cancel semantics (stop means the owned workers are joined, not abandoned).

## Interface (hermes.tools.media.stt)

| Name | Job |
|---|---|
| `open_stream(ctx, on_partial=None, rate=16000) -> LiveTranscription \| None` | a started live session for the profile's provider; None = use the file path |
| `LiveTranscription.feed(pcm) / .finish(timeout=20) -> Transcript / .cancel() / .close() / .partial / .phase` | one utterance; context manager |
| `streaming_available(ctx) -> bool` | the probe, opens nothing |
| `WIRES` | providers with a live wire (openai, xai, elevenlabs); the ledger reads it |
| `Phase` | CONNECTING -> LISTENING -> ENDING -> DONE |

## Slices

1. Extras at main's pins (f6d660dbf9). 2. Live transcription + differential (0db22909f2, 8a834dc70b).
3. Hosted replays and local engines for real (704273c08c, 46b5ef8919, fa3a7c2cf1, ba977b0eb4, c0cd644763);
   resampler fix 6e84363ff3; lifecycle tests fff1621712. Ledger on these tests: speech 23/24 (neutts not reachable).

## From panels (2026-12-19 10:30 UTC): ElevenLabs account voices (rw/panels 0ee1b59072 + d4cfee63ed, MP9)
hermes/tools/media/tts/voices.py gains `account_voices(base_url, key, environ) -> AccountVoices` (main's
/api/audio/elevenlabs/voices: GET /v1/voices, labels "Name (category)", 401/403 -> unauthorized), exported from
hermes.tools.media.tts; rpc/handlers/voice.py gains `voice.elevenlabs_voices` for the desktop's voice ID list.
Question for you: main's /api/audio/stt-lease and /api/audio/tts-lease warm the local STT model / TTS engine when the
desktop opens a voice session or turns on read-aloud (first reply without load as dead air). The rewrite has no
warm-up; it touches your LocalModels cache. Do you want it, and who builds it? I have not touched it.
