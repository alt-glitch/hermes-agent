"""Blocking audio operations on the machine Hermes runs on (its microphone and speakers), called from one
audio worker at a time: the terminal's push-to-talk (`voice.record`), wake listening, spoken replies.

A take remains in memory until the chosen recognizer needs a file. A broken realtime socket
can therefore fall back to one upload of the complete take, without reopening the mic.
"""

import importlib
import io
import math
import queue
import tempfile
import threading
import wave
from array import array
from collections import deque
from collections.abc import Buffer, Callable, Generator, Mapping
from contextlib import AbstractContextManager, ExitStack, closing, contextmanager, suppress
from pathlib import Path
from typing import Protocol, runtime_checkable

from websockets.exceptions import WebSocketException

from hermes.core.config.store import Config, ConfigStore
from hermes.core.config.views import SttLocalSection, VoiceSection, WakeWordSection
from hermes.core.home import Home
from hermes.core.i18n import Strings
from hermes.core.units import seconds
from hermes.model import Cancel
from hermes.tools.media import stt, tts, wake
from hermes.tools.media.stt import streaming
from hermes.tools.media.stt.cache import LocalModels
from pm import Extras, InstallError, Layout

_STREAM_ERRORS = (WebSocketException, OSError, ValueError, RuntimeError, ImportError)


class AudioError(Exception):
    """An audio failure safe to show in the prompt."""


class _Output(Protocol):
    def write(self, data: bytes) -> bool: ...
    def abort(self) -> None: ...


@runtime_checkable
class _Device(Protocol):
    """The PortAudio functions used by the terminal. Optional until a user requests audio."""

    PortAudioError: type[Exception]

    def query_devices(self, device: object, kind: str) -> Mapping[str, float]: ...
    def check_input_settings(self, *, device: object, channels: int, dtype: str, samplerate: int) -> None: ...
    def RawInputStream(self, *, device: object, channels: int, dtype: str, samplerate: int, blocksize: int,
                       callback: Callable[[Buffer, int, object, object], None]) -> AbstractContextManager[object]: ...
    def RawOutputStream(self, *, channels: int, dtype: str, samplerate: int) -> AbstractContextManager[_Output]: ...


def context(home: Home, environ: Mapping[str, str], cancel: Cancel, *, fixed: Config | None = None) -> stt.HomeSpeech:
    """The speech settings of *home*: its config.yaml and .env read now, or *fixed* (a session that ignores the
    user's config)."""
    env = dict(environ)
    if fixed is not None:
        config = fixed
    else:
        store = ConfigStore(home.path)
        env.update(store.env().resolve(env))
        config = store.load(lookup=env.get)
    packages = Extras.load(Layout.resolve({**env, "HERMES_HOME": str(home.path)}))
    return stt.HomeSpeech(home, env, config, packages, cancel)


def _sound(ctx: stt.HomeSpeech) -> _Device:
    try:
        ctx.packages.ensure("audio-io")
        sound = importlib.import_module("sounddevice")
    except (OSError, ImportError, InstallError):
        raise AudioError("Install the audio-io extra and PortAudio, then retry /voice on.") from None
    if not isinstance(sound, _Device):
        raise AudioError("The installed sounddevice package cannot open raw audio streams.")
    return sound


def check(ctx: stt.HomeSpeech, strings: Strings) -> str:
    if not stt.Settings.of(ctx).configured_provider():
        raise AudioError(strings("cli.voice.err_stt_provider"))
    sound = _sound(ctx)
    try:
        device = ctx.config.view(WakeWordSection).input_device
        if sound.query_devices(device, "input")["max_input_channels"] > 0:
            return ""
    except (ValueError, OSError, sound.PortAudioError):
        pass
    raise AudioError(strings("cli.voice.err_audio_capture") + " Check the microphone and recording permissions.")


def listen(ctx: stt.HomeSpeech, armed: Callable[[str], None]) -> str:
    plan = wake.Plan.of(ctx, terminal=True)
    with closing(wake.Listener(ctx, plan)) as listener:
        armed(plan.phrase)
        while not ctx.cancel.wait(seconds(0.05)):
            if profile := listener.poll():
                return profile
    return ""


def _beep(sound: _Device, cfg: VoiceSection, frequency: int) -> None:
    if not cfg.beep_enabled or cfg.beep_volume <= 0:
        return
    volume = min(1, cfg.beep_volume) * 32767
    tone = array("h", (round(volume * math.sin(i * frequency * math.tau / 16000) * math.sin(i * math.pi / 1280))
                       for i in range(1280)))
    with suppress(sound.PortAudioError, OSError, ValueError), sound.RawOutputStream(
        channels=1, samplerate=16000, dtype="int16"
    ) as output:
        output.write(tone.tobytes())


@contextmanager
def _input(sound: _Device, ctx: stt.HomeSpeech, rate: int) -> Generator[queue.Queue[bytes]]:
    """Never wait on the network or model inside PortAudio's callback."""
    frames: queue.Queue[bytes] = queue.Queue(maxsize=100)
    overflow = threading.Event()

    def feed(data: Buffer, _count: int, _time: object, status: object) -> None:
        if status or frames.full():
            overflow.set()
        else:
            frames.put_nowait(bytes(data))

    device = ctx.config.view(WakeWordSection).input_device
    try:
        sound.check_input_settings(device=device, channels=1, dtype="int16", samplerate=rate)
    except (ValueError, OSError, sound.PortAudioError):
        rate = round(sound.query_devices(device, "input")["default_samplerate"])
    with sound.RawInputStream(device=device, channels=1, samplerate=rate, dtype="int16", blocksize=round(rate / 10),
                              callback=feed):
        yield frames
    if overflow.is_set():
        raise AudioError("The microphone dropped audio. Check the device and try recording again.")


def _pcm(raw: bytes, rate: int) -> tuple[bytes, float]:
    samples = array("h", raw)
    size = rate // 10
    if len(samples) != size:
        samples = array("h", (samples[i * len(samples) // size] for i in range(size)))
        raw = samples.tobytes()
    return raw, math.sqrt(sum(x * x for x in samples) / size)


def _frame(frames: queue.Queue[bytes], ctx: stt.HomeSpeech, rate: int) -> tuple[bytes, float]:
    for _ in range(20):
        ctx.cancel.check()
        try:
            return _pcm(frames.get(timeout=0.1), rate)
        except queue.Empty:
            pass
    raise AudioError("No microphone data received. Check the input device and permissions.")


def _interjection(frames: queue.Queue[bytes], ctx: stt.HomeSpeech, playing: threading.Event) -> bytearray:
    """Keep the previous 1.2 s in memory only. Estimate the quiet room before speech, never
    calibrating on the speakers. Suppress the first playback frames and require 300 ms onset."""
    cfg = ctx.config.view(VoiceSection)
    recent: deque[bytes] = deque(maxlen=12)
    quiet: deque[float] = deque(maxlen=30)
    grace = max(0, round(cfg.barge_in_grace_seconds * 10))
    above = 0
    while True:
        block, level = _frame(frames, ctx, 16000)
        recent.append(block)
        audible = playing.is_set()
        if audible and grace:
            grace -= 1
            above = 0
            continue
        floor = max(cfg.silence_threshold, sorted(quiet)[int(len(quiet) * 0.9)] if quiet else 0)
        trigger = min(4000, max(floor * cfg.barge_in_threshold_multiplier,
                                1500 if audible else cfg.silence_threshold * 2))
        if level > trigger:
            above += 1
            if above >= 3:
                return bytearray().join(recent)
        else:
            above = 0
            if not audible:
                quiet.append(level)


def _capture(ctx: stt.HomeSpeech, rate: int, stop: threading.Event, started: Callable[[], None],
             send: Callable[[bytes], None], monitor: threading.Event | None) -> bytes:
    sound = _sound(ctx)
    cfg = ctx.config.view(VoiceSection)
    if monitor is None:
        _beep(sound, cfg, 880)
    heard = monitor is not None
    quiet = 0
    with _input(sound, ctx, rate) as frames:
        data = _interjection(frames, ctx, monitor) if monitor is not None else bytearray()
        started()
        for _ in range(max(1, cfg.max_recording_seconds) * 10):
            if stop.is_set():
                break
            ctx.cancel.check()
            block, level = _frame(frames, ctx, rate)
            data.extend(block)
            send(block)
            if level > cfg.silence_threshold:
                heard, quiet = True, 0
            else:
                quiet += 1
                if quiet >= (cfg.silence_duration * 10 if heard else 100):
                    break
    ctx.cancel.check()
    _beep(sound, cfg, 660)
    return bytes(data) if heard else b""


def record(ctx: stt.HomeSpeech, models: LocalModels, stop: threading.Event, started: Callable[[], None],
           partial: Callable[[str], None], processing: Callable[[], None],
           monitor: threading.Event | None = None) -> str:
    rate = 16000
    stream = None
    with ExitStack() as resources:
        # Any connection, parsing or transport failure leaves the normal provider path intact.
        with suppress(*_STREAM_ERRORS):
            target = streaming.plan(stt.Settings.of(ctx), opening=True) if monitor is None else None
            if target:
                stream = resources.enter_context(closing(streaming.Stream(target)))
                rate = target.sample_rate

        def send(block: bytes) -> None:
            nonlocal stream
            if stream is not None:
                try:
                    partial(stream.feed(block))
                except _STREAM_ERRORS:
                    stream = None

        ctx.cancel.check()
        data = _capture(ctx, rate, stop, started, send, monitor)
        if not data:
            return ""
        processing()
        if stream is not None:
            with suppress(*_STREAM_ERRORS):
                return stream.finish().strip()

    ctx.cancel.check()
    with tempfile.TemporaryDirectory(dir=ctx.home.mkdir("cache", "voice")) as tmp:
        path = Path(tmp) / "recording.wav"
        with wave.open(str(path), "wb") as wav:
            wav.setparams((1, 2, rate, 0, "NONE", ""))
            wav.writeframes(data)
        timeout = ctx.config.view(SttLocalSection).unload_after_idle_seconds
        with models.borrow(seconds(timeout)) as held:
            result = stt.transcribe(path, ctx, models=held)
        if not result.success and not result.no_speech:
            raise AudioError("Check the selected transcription provider.")
        return result.transcript.strip()


def _wav(ctx: stt.HomeSpeech, clip: tts.Clip) -> bytes:
    if clip.mime == "audio/wav":
        return clip.audio
    ffmpeg = tts.find_tool("ffmpeg", ctx.environ, ctx.cancel)
    if not ffmpeg:
        raise AudioError("Install ffmpeg to play compressed audio or choose a WAV voice.")
    with tempfile.TemporaryDirectory(dir=ctx.home.mkdir("cache", "voice")) as tmp:
        source, target = Path(tmp) / "audio", Path(tmp) / "audio.wav"
        source.write_bytes(clip.audio)
        result = ffmpeg.run(["-nostdin", "-protocol_whitelist", "file", "-format_whitelist",
                             "mp3,ogg,aac,flac,mov,matroska,webm,wav", "-i", str(source), "-vn",
                             "-ac", "1", "-ar", "24000", "-c:a", "pcm_s16le", str(target)])
        if result.returncode != 0:
            raise AudioError("Could not decode this voice's audio.")
        return target.read_bytes()


def speak(ctx: stt.HomeSpeech, answer: str, playing: threading.Event) -> str:
    text = tts.spoken_text(answer)
    if not text:
        return ""
    sound = _sound(ctx)
    for clip in tts.speech_clips(text, ctx, max_bytes=45 * 1024 * 1024):
        ctx.cancel.check()
        with wave.open(io.BytesIO(_wav(ctx, clip))) as wav:
            rate = wav.getframerate()
            kind = {1: "uint8", 2: "int16", 3: "int24", 4: "int32"}[wav.getsampwidth()]
            with sound.RawOutputStream(samplerate=rate, channels=wav.getnchannels(), dtype=kind) as output:
                playing.set()
                while block := wav.readframes(max(1, rate // 20)):
                    if ctx.cancel.is_set:
                        output.abort()
                        ctx.cancel.check()
                    output.write(block)
    return text
