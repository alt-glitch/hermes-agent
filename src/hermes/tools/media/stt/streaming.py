"""Live transcription while the user speaks (`stt.streaming: true`): voice mode feeds microphone PCM to a
`LiveTranscription`, shows each partial transcript as it comes, and takes the final one at the end of
speech. Every failure is a `Transcript` the caller falls back from to the recorded file.

A session owns two threads and one websocket. The runner connects, reads server events and closes the
socket; the writer sends audio and the end of speech. Each blocking step is bounded (connect, the wait for
the final transcript, the close handshake), and `close()` returns only after both threads have stopped.
"""

import logging
import queue
import threading
import time
from collections.abc import Callable, Mapping
from enum import Enum
from types import MappingProxyType

from websockets.exceptions import WebSocketException
from websockets.sync.client import ClientConnection, connect

from hermes.core.scalars import parse_bool
from hermes.tools.media.stt.resample import Resampler
from hermes.tools.media.stt.settings import Settings, Speech, Transcript, provider, xai_model
from hermes.tools.media.stt.wires import (
    OPENAI_LIVE_MODEL,
    RATE,
    ElevenLabsWire,
    Failed,
    Final,
    Frame,
    Heard,
    OpenAIWire,
    Opened,
    Partial,
    Wire,
    XAIWire,
    event_of,
)
from hermes.tools.media.tts import EndpointUnavailable

logger = logging.getLogger(__name__)

CONNECT_SECONDS = 10.0
FINAL_SECONDS = 20.0      # from the end of speech to the final transcript
_POLL = 0.25              # how often a waiting reader looks at whether the session ended


class Phase(Enum):
    CONNECTING = "connecting"
    LISTENING = "listening"   # audio flows
    ENDING = "ending"         # the end of speech was sent; waiting for the final transcript
    DONE = "done"             # a result is set; the threads are stopping or stopped


_MOVES: Mapping[Phase, frozenset[Phase]] = MappingProxyType({
    Phase.CONNECTING: frozenset({Phase.LISTENING, Phase.DONE}),
    Phase.LISTENING: frozenset({Phase.ENDING, Phase.DONE}),
    Phase.ENDING: frozenset({Phase.DONE}),
    Phase.DONE: frozenset(),
})


class Signal(Enum):
    """What the writer is told besides audio."""

    READY = "ready"   # the server accepts audio now: send what was held
    END = "end"       # the user stopped speaking
    STOP = "stop"


class LiveTranscription:
    """One utterance. `feed` from any thread, `finish` once for the final `Transcript`, `close` always
    (or use it as a context manager). `on_partial` runs on the session's reader thread."""

    def __init__(self, wire: Wire, on_partial: Callable[[str], None] | None = None, rate: int = RATE) -> None:
        self.wire = wire
        self.provider = wire.provider
        self._on_partial = on_partial
        self._to_rate = Resampler(rate, RATE)
        self._commands: queue.Queue[bytes | Signal] = queue.Queue()
        self._lock = threading.Lock()
        self._phase = Phase.CONNECTING
        self._ending_at = 0.0
        self._result: Transcript | None = None
        self._done = threading.Event()
        self._open = threading.Event()
        if not wire.waits_for_open:
            self._open.set()
        self._partial = ""
        self._runner = threading.Thread(target=self._run, name=f"stt-live-{self.provider}", daemon=True)

    # The caller's side.

    def start(self) -> LiveTranscription:
        self._runner.start()
        return self

    @property
    def phase(self) -> Phase:
        return self._phase

    @property
    def partial(self) -> str:
        return self._partial

    def feed(self, pcm: bytes) -> None:
        if pcm and not self._done.is_set():
            self._commands.put(bytes(pcm))

    def finish(self, timeout: float = FINAL_SECONDS) -> Transcript:
        """End of speech: wait up to *timeout* seconds for the final transcript."""
        self._commands.put(Signal.END)
        if not self._done.wait(timeout):
            self.cancel()
            return self._failed("live transcription timed out")
        assert self._result is not None
        return self._result

    def cancel(self) -> None:
        self._settle(self._failed("cancelled"))

    def close(self) -> None:
        """Cancel unless finished, then wait for both threads (each blocking step is bounded)."""
        self.cancel()
        if self._runner.is_alive() and self._runner is not threading.current_thread():
            self._runner.join()

    def __enter__(self) -> LiveTranscription:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # Shared by both threads.

    def _failed(self, message: str) -> Transcript:
        return Transcript.failed(message, self.provider)

    def _move(self, to: Phase) -> bool:
        with self._lock:
            if to not in _MOVES[self._phase]:
                return False
            self._phase = to
            if to is Phase.ENDING:
                self._ending_at = time.monotonic()
            return True

    def _settle(self, result: Transcript) -> None:
        """The first result wins; it also tells both threads to stop."""
        if self._move(Phase.DONE):
            self._result = result
            self._done.set()
            self._commands.put(Signal.STOP)

    def _hear(self, heard: Heard) -> None:
        match heard:
            case Opened():
                self._open.set()
                self._commands.put(Signal.READY)
            case Partial(text):
                self._show(text.strip())
            case Final(text):
                self._settle(Transcript.ok(text.strip(), self.provider))
            case Failed(message):
                self._settle(self._failed(message))

    def _show(self, text: str) -> None:
        if not text or text == self._partial:
            return
        self._partial = text
        if self._on_partial is None:
            return
        try:
            self._on_partial(text)
        except Exception:   # the caller's renderer must not take the transcript down with it
            logger.debug("live transcript callback raised", exc_info=True)

    # The runner: connect, read, close.

    def _run(self) -> None:
        try:
            socket = connect(self.wire.url, additional_headers=dict(self.wire.headers),
                             open_timeout=CONNECT_SECONDS, close_timeout=1, max_size=None)
        except (OSError, WebSocketException) as error:
            self._settle(self._failed(f"live transcription failed: {error}"))
            return
        writer = threading.Thread(target=self._write, args=(socket,), name=f"stt-live-{self.provider}-send",
                                  daemon=True)
        try:
            if self._move(Phase.LISTENING):
                self._send(socket, self.wire.opening())
                writer.start()
                self._read(socket)
        except (OSError, WebSocketException) as error:
            self._settle(self._failed(f"live transcription failed: {error}"))
        finally:
            self._settle(self._failed("live transcription stopped"))
            socket.close()   # first: a send stuck on a full buffer fails instead of blocking the join
            if writer.is_alive():
                writer.join()

    def _read(self, socket: ClientConnection) -> None:
        while not self._done.is_set():
            if self._phase is Phase.ENDING and time.monotonic() - self._ending_at > FINAL_SECONDS:
                self._settle(self._failed("provider never finalized the transcript"))
                return
            try:
                raw = socket.recv(timeout=_POLL)
            except TimeoutError:
                continue
            if (event := event_of(raw)) is not None:
                for heard in self.wire.heard(event, self._phase is Phase.ENDING):
                    self._hear(heard)

    # The writer: audio out, then the end of speech.

    def _send(self, socket: ClientConnection, frames: list[Frame]) -> None:
        for frame in frames:
            socket.send(frame)

    def _write(self, socket: ClientConnection) -> None:
        held: list[bytes] = []
        try:
            while (item := self._commands.get()) is not Signal.STOP and not self._done.is_set():
                match item:
                    case Signal.READY:
                        for chunk in held:
                            self._send(socket, self.wire.audio(chunk))
                        held.clear()
                    case Signal.END:
                        if not self._open.is_set():
                            held.clear()   # the server never took audio: nothing it could transcribe
                        self._end(socket)
                    case bytes() as chunk if self._open.is_set():
                        self._send(socket, self.wire.audio(self._to_rate(chunk)))
                    case bytes() as chunk:
                        held.append(self._to_rate(chunk))
        except (OSError, WebSocketException) as error:
            self._settle(self._failed(f"live transcription failed: {error}"))

    def _end(self, socket: ClientConnection) -> None:
        ending = self.wire.ending()
        if isinstance(ending, Final):
            self._settle(Transcript.ok(ending.text, self.provider))
        elif self._move(Phase.ENDING):
            self._send(socket, ending)


# Which provider streams, and how its wire is made from the settings.

def _openai(settings: Settings, language: str | None, prompt: str | None) -> Wire | None:
    try:
        endpoint = settings.openai_endpoint()
    except EndpointUnavailable:
        return None
    if endpoint.managed:   # the managed gateway proxies the REST audio API, not the Realtime socket
        return None
    model = str(settings.own("openai").get("streaming_model") or OPENAI_LIVE_MODEL)
    return OpenAIWire(endpoint.api_key, endpoint.base_url, model, language, prompt)


def _xai(settings: Settings, language: str | None, prompt: str | None) -> Wire | None:
    if not (key := settings.key("XAI_API_KEY")):   # an API key only, as Desktop's wire
        return None
    own = settings.own("xai")
    base = str(own.get("base_url") or settings.key("XAI_STT_BASE_URL") or "https://api.x.ai/v1")
    return XAIWire(key, base, xai_model(own.get("model"), settings.environ), language)


def _elevenlabs(settings: Settings, language: str | None, prompt: str | None) -> Wire | None:
    if not (key := settings.key("ELEVENLABS_API_KEY")):
        return None
    base = str(settings.own("elevenlabs").get("base_url") or settings.key("ELEVENLABS_STT_BASE_URL")
               or "https://api.elevenlabs.io/v1")
    return ElevenLabsWire(key, base, language)


WIRES: Mapping[str, Callable[[Settings, str | None, str | None], Wire | None]] = MappingProxyType({
    "openai": _openai, "xai": _xai, "elevenlabs": _elevenlabs})


def live_wire(settings: Settings) -> Wire | None:
    """The wire the configured provider would stream over, or None: streaming is off, the provider has no
    live wire, or it lacks credentials. Opens nothing."""
    if not parse_bool(settings.stt.get("streaming", False), False):
        return None
    name = provider(settings)
    if (make := WIRES.get(name)) is None:
        return None
    language = settings.language(name, *(("language_code",) if name == "elevenlabs" else ()))
    prompt = settings.stt.get("prompt")
    prompt = prompt.strip() if isinstance(prompt, str) else ""
    return make(settings, language, prompt or None)


def streaming_available(ctx: Speech) -> bool:
    return live_wire(Settings.of(ctx)) is not None


def open_stream(ctx: Speech, on_partial: Callable[[str], None] | None = None,
                rate: int = RATE) -> LiveTranscription | None:
    """A started session for the profile's provider, fed PCM at *rate* Hz; None means use the file path."""
    wire = live_wire(Settings.of(ctx))
    return LiveTranscription(wire, on_partial, rate).start() if wire is not None else None
