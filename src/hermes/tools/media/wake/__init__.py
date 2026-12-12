"""On-device detection, owned by a single client across all profiles in a home.

A listener consumes either client PCM or bounded blocks from PortAudio. Once it matches, the
caller closes it before switching the microphone over to transcription. No audio is saved.
"""

import importlib
from collections import deque
from contextlib import ExitStack, suppress
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from hermes.core import fs
from hermes.core.config.views import WakeWordSection
from hermes.tools.media.wake.engines import Detector, WakeError, detector

if TYPE_CHECKING:
    from hermes.tools.media.stt import HomeSpeech


class Busy(WakeError):
    """Another window, profile or process owns the microphone."""


@dataclass(frozen=True, slots=True)
class Plan:
    config: WakeWordSection
    enabled: bool
    provider: str
    phrase: str
    capture: Literal["client", "local"]

    @classmethod
    def of(cls, speech: HomeSpeech, *, terminal: bool = False) -> Plan:
        cfg = speech.config.view(WakeWordSection)
        surfaces = {"", "auto", "cli", "tui"} if terminal else {"", "auto", "gui"}
        enabled = cfg.enabled and cfg.surface.lower().strip() in surfaces
        provider = cfg.provider.lower().strip()
        if provider in {"", "auto"}:
            provider = next((name for name in ("openwakeword", "sherpa", "porcupine")
                             if speech.packages.supported(f"wake-{name}")), "")
        capture = cfg.capture.lower().strip()
        local = terminal or capture == "local" or (
            enabled and capture in {"", "auto"} and _has_device(cfg.input_device)
        )
        return cls(cfg, enabled, provider, cfg.phrase.strip() or "hey hermes", "local" if local else "client")


def _has_device(device: object) -> bool:
    """Auto prefers an installed process microphone. Probing must never install audio packages."""
    try:
        sound = importlib.import_module("sounddevice")
        return sound.query_devices(device, "input")["max_input_channels"] > 0
    except Exception:
        return False


class Listener:
    def __init__(self, speech: HomeSpeech, plan: Plan) -> None:
        self.plan = plan
        self._blocks: deque[bytes] = deque(maxlen=16)
        self._mic: Any = None
        with ExitStack() as resources:
            path = speech.home.root / "runtime" / "wake-word.lock"
            path.parent.mkdir(parents=True, exist_ok=True)
            lock = resources.enter_context(path.open("a+b"))
            if not fs.try_lock(lock.fileno()):
                raise Busy("Another Hermes window is already listening for a wake word.")
            resources.callback(fs.unlock, lock.fileno())
            self._detector: Detector = detector(speech, plan, resources)
            self.frame_length = self._detector.frame_length
            if plan.capture == "local":
                self._start_mic(speech, resources)
            self._resources = resources.pop_all()

    def _start_mic(self, speech: HomeSpeech, resources: ExitStack) -> None:
        try:
            speech.packages.ensure("audio-io")
            sound = importlib.import_module("sounddevice")
            device = self.plan.config.input_device
            rate = 16000
            try:
                sound.check_input_settings(device=device, channels=1, dtype="int16", samplerate=rate)
            except Exception:
                rate = round(sound.query_devices(device, "input")["default_samplerate"])
            frames = round(self.frame_length * rate / 16000)
            self._mic = sound.RawInputStream(device=device, channels=1, dtype="int16", samplerate=rate,
                                             blocksize=frames, callback=self._capture)
            resources.callback(self._stop_mic)
            self._mic.start()
        except Exception:
            raise WakeError(
                "Could not start the server microphone. Check the input device or use client capture."
            ) from None

    def _stop_mic(self) -> None:
        with suppress(Exception):
            self._mic.abort()
        with suppress(Exception):
            self._mic.close()

    def _capture(self, data: Any, frames: int, timing: Any, status: Any) -> None:
        self._blocks.append(bytes(data))

    def poll(self) -> str | None:
        if self._mic is None or not self._mic.active:
            raise WakeError("The server microphone stopped responding.")
        for _ in range(len(self._blocks)):
            block = self._blocks.popleft()
            if len(block) != self.frame_length * 2:
                np = importlib.import_module("numpy")
                pcm = np.frombuffer(block, dtype="<i2")
                block = np.interp(np.linspace(0, len(pcm) - 1, self.frame_length),
                                  np.arange(len(pcm)), pcm).astype("<i2").tobytes()
            if detected := self.feed(block):
                return detected
        return None

    def feed(self, block: bytes) -> str | None:
        if len(block) != self.frame_length * 2:
            raise ValueError("Expected one complete wake word frame")
        return self._detector.match(block)

    def close(self) -> None:
        self._resources.close()
        self._blocks.clear()


__all__ = ["Busy", "Listener", "Plan", "WakeError"]
