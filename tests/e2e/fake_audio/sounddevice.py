"""A stand-in for the `sounddevice` package (PortAudio), for end-to-end tests of a server in another process: put
this directory first on that process's PYTHONPATH. A microphone stream, once started, plays a script from
`FAKE_MICROPHONE`: `speech` (a second of voice, then silence), `silence`, or `forever` (voice until the stream
stops). `FAKE_MICROPHONE_OPENED`, when set, names a file written as a stream opens (a test can wait for the take
to be recording). Speakers swallow what they are given.
"""

import os
import threading
import time
from collections.abc import Callable
from typing import Any

PortAudioError = OSError


def query_devices(device: object = None, kind: str = "input") -> dict[str, float]:
    return {"max_input_channels": 1.0, "default_samplerate": 16000.0}


def check_input_settings(**_: Any) -> None:
    return None


class RawInputStream:
    def __init__(self, *, blocksize: int, callback: Callable[[bytes, int, object, object], None], **_: Any) -> None:
        self._block, self._callback = blocksize, callback
        self._running = threading.Event()
        self._thread = threading.Thread(target=self._play, daemon=True)

    def _play(self) -> None:
        script = os.environ.get("FAKE_MICROPHONE", "speech")
        voice, quiet = b"\x00\x20" * self._block, b"\x00\x00" * self._block
        played = 0
        while self._running.is_set():
            loud = script == "forever" or (script == "speech" and played < 10)
            self._callback(voice if loud else quiet, self._block, None, None)
            played += 1
            time.sleep(0.02)

    def __enter__(self) -> RawInputStream:
        self._running.set()
        self._thread.start()
        if opened := os.environ.get("FAKE_MICROPHONE_OPENED"):
            with open(opened, "a") as marker:
                marker.write("opened\n")
        return self

    def __exit__(self, *_: object) -> None:
        self._running.clear()
        self._thread.join(timeout=5)


class RawOutputStream:
    def __init__(self, **_: Any) -> None:
        pass

    def write(self, data: bytes) -> bool:
        return False

    def abort(self) -> None:
        return None

    def __enter__(self) -> RawOutputStream:
        return self

    def __exit__(self, *_: object) -> None:
        return None
