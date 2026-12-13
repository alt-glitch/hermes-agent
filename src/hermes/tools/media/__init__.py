"""Media tools and the speech features beside them.

- `image`: image_generate.
- `video`: video_generate and xAI's edit and extend tools.
- `tts`: the text_to_speech tool, the spoken-text cleaner, and the voice plumbing speech shares
  (command providers, the OpenAI audio endpoint, ffmpeg).
- `stt`: `transcribe`, the voice-message transcription the CLI and gateway call (not a model tool).
"""

__all__ = ["clipboard", "fal_queue", "image", "imagine", "petdex", "sprites", "stt", "tts", "video", "vision", "wake"]
