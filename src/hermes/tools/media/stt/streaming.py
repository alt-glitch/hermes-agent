"""Optional live dictation. The provider socket stays with the profile that owns the take.

One caller submits ordered PCM frames. WebSockets' reader buffers events between submissions.
Each submission drains the available partials, and only finish waits for committed text.
"""

import base64
import json
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlencode

from hermes.core.endpoint import Endpoint
from hermes.core.scalars import parse_bool
from hermes.core.units import Seconds, seconds
from hermes.tools.media.stt.settings import Settings, model_for, provider

_OPENAI_LIVE = "gpt-live-transcribe"


@dataclass(frozen=True, slots=True)
class StreamPlan:
    provider: str
    sample_rate: int
    url: str
    headers: dict[str, str] = field(repr=False)
    setup: dict[str, Any] | None = field(default=None, repr=False)


def plan(settings: Settings, *, opening: bool = False) -> StreamPlan | None:
    """No socket is created while checking availability. Unsupported or disabled means normal upload."""
    if not parse_bool(settings.stt.get("streaming"), False):
        return None
    name = provider(settings)
    own = settings.own(name)
    language = settings.language(name, "language_code")
    setup = None
    rate = 16000
    if name == "openai":
        api = settings.openai_endpoint()
        if api.managed:
            return None
        base, auth = api.base_url, {"Authorization": f"Bearer {api.api_key}"}
        path, query = "realtime", {"intent": "transcription"}
        rate = 24000
        model = str(own.get("streaming_model") or _OPENAI_LIVE)
        options: dict[str, Any] = {"model": model}
        if language:
            if model == _OPENAI_LIVE:
                options["languages"] = [language]
            else:
                options["language"] = language
        prompt = settings.stt.get("prompt")
        if isinstance(prompt, str) and prompt.strip():
            options["prompt"] = prompt[-1000:]
        audio = {"format": {"type": "audio/pcm", "rate": rate}, "transcription": options, "turn_detection": None}
        setup = {"type": "session.update", "session": {"type": "transcription", "audio": {"input": audio}}}
    elif name == "xai":
        access = settings.xai_endpoint(may_refresh=opening)
        if access is None:
            return None
        base = access.base_url
        auth = {"Authorization": f"Bearer {access.token}"}
        path = "stt"
        query = {"model": model_for(name, settings, None), "sample_rate": str(rate), "encoding": "pcm",
                 "interim_results": "true"}
        if language:
            query["language"] = language
    elif name == "elevenlabs":
        base = str(own.get("base_url") or settings.key("ELEVENLABS_STT_BASE_URL") or "https://api.elevenlabs.io/v1")
        auth = {"xi-api-key": settings.key("ELEVENLABS_API_KEY")}
        path = "speech-to-text/realtime"
        query = {"model_id": "scribe_v2_realtime", "audio_format": "pcm_16000", "commit_strategy": "vad"}
        if language:
            query["language_code"] = language
    else:
        return None

    try:
        endpoint = Endpoint.parse(base)
    except ValueError:
        return None
    if endpoint.userinfo or endpoint.query or not (endpoint.scheme == "https" or
                                                  (endpoint.scheme == "http" and endpoint.is_loopback)):
        return None
    url = f"{endpoint.url.replace('http', 'ws', 1)}/{path}?{urlencode(query)}"
    return StreamPlan(name, rate, url, auth, setup)


class Stream:
    def __init__(self, target: StreamPlan, *, check_owner: Callable[[], None] | None = None) -> None:
        from websockets.sync.client import connect

        self.provider = target.provider
        self._committed: list[str] = []
        self._chunks: list[str] = []
        self._pending = ""
        self._ending = False
        self._socket = connect(target.url, additional_headers=target.headers, open_timeout=6, close_timeout=1,
                               max_size=1024 * 1024, compression=None)
        try:
            if check_owner is not None:
                check_owner()
            if target.setup:
                self._socket.send(json.dumps(target.setup))
            if self.provider == "xai":
                # xAI discards frames before transcript.created.
                until = seconds(time.monotonic() + 6)
                while (event := self._read(until)).get("type") != "transcript.created":
                    self._event(event)
        except Exception:
            self.close()
            raise

    def close(self) -> None:
        with suppress(Exception):
            self._socket.close()

    def _read(self, deadline: Seconds | None) -> dict[str, Any]:
        timeout = deadline - time.monotonic() if deadline is not None else 0.0
        if timeout < 0:
            raise TimeoutError
        message = json.loads(self._socket.recv(timeout=timeout))
        if not isinstance(message, dict):
            raise ValueError("Expected a transcription event")
        return message

    def _text(self) -> str:
        return " ".join(part for part in (*self._committed, *self._chunks, self._pending) if part).strip()

    def _event(self, event: dict[str, Any]) -> bool:
        kind = str(event.get("type") or event.get("message_type") or "")
        text = str(event.get("text") or "").strip()
        if kind == "error" or "error" in event:
            if self.provider == "openai" and "buffer too small" in str(event.get("error", "")).lower():
                self._pending = ""
                return True
            raise ValueError("The transcription service refused this stream")
        if kind.endswith("input_audio_transcription.delta"):
            self._pending += str(event.get("delta") or "")
        elif kind.endswith("input_audio_transcription.completed"):
            self._pending = str(event.get("transcript") or self._pending)
            return True
        elif kind == "transcript.partial":
            if event.get("speech_final"):
                self._committed.append(text)
                self._chunks.clear()
                self._pending = ""
            elif event.get("is_final"):
                self._chunks.append(text)
                self._pending = ""
            else:
                self._pending = text
        elif kind == "transcript.done":
            return True
        elif kind == "partial_transcript":
            self._pending = text
        elif kind == "committed_transcript":
            self._committed.append(text)
            self._pending = ""
            return self._ending
        elif kind in {"insufficient_audio_activity", "commit_throttled"}:
            return self._ending
        return False

    def _send(self, pcm: bytes) -> None:
        if self.provider == "xai":
            self._socket.send(json.dumps({"type": "audio.done"}) if self._ending else pcm)
        elif self.provider == "openai":
            frame = ({"type": "input_audio_buffer.commit"} if self._ending else
                     {"type": "input_audio_buffer.append", "audio": base64.b64encode(pcm).decode()})
            self._socket.send(json.dumps(frame))
        else:
            self._socket.send(json.dumps({"message_type": "input_audio_chunk", "sample_rate": 16000,
                                          "commit": self._ending, "audio_base_64": base64.b64encode(pcm).decode()}))

    def feed(self, pcm: bytes) -> str:
        self._send(pcm)
        for _ in range(128):
            try:
                event = self._read(None)
            except TimeoutError:
                break
            if self._event(event):
                raise ValueError("The transcription stream ended before the recording")
        return self._text()

    def finish(self) -> str:
        self._ending = True
        self._send(b"")
        until = seconds(time.monotonic() + 10)
        while not self._event(self._read(until)):
            pass
        return self._text()
