"""A stand-in for `pyopen_wakeword` (openWakeWord), for end-to-end tests of a server in another process (on its
PYTHONPATH with the stand-in `sounddevice`): a block of voice from the stand-in microphone scores as the wake
phrase, silence does not."""

from collections.abc import Iterator


class OpenWakeWordFeatures:
    @classmethod
    def from_builtin(cls) -> OpenWakeWordFeatures:
        return cls()

    def process_streaming(self, block: bytes) -> Iterator[float]:
        yield max(block[1::2], default=0) / 0x20   # the stand-in microphone's voice is 0x2000 per sample

    def close(self) -> None:
        return None


class OpenWakeWord:
    @classmethod
    def from_model(cls, ref: str) -> OpenWakeWord:
        return cls()

    def process_streaming(self, loudness: float) -> Iterator[float]:
        yield min(1.0, loudness)

    def close(self) -> None:
        return None
