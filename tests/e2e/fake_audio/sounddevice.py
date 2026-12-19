"""A stand-in for the `sounddevice` package (PortAudio), for end-to-end tests of a server in another process: put
this directory first on that process's PYTHONPATH. A microphone stream, once started, plays a script from
`FAKE_MICROPHONE`: `speech` (a second of voice, then silence), `silence`, or `forever` (voice until the stream
stops), or from the file `FAKE_MICROPHONE_SCRIPT` names (one word, read at every block; or one line per stream,
`after:N` among them). `FAKE_MICROPHONE_OPENED`, when set, names a file written as a stream opens (a test can
wait for the take to be recording); `FAKE_MICROPHONE_SPOKE` one written once a stream has given ten blocks of voice
(a test that stops a take and expects words waits for it: a Stop the moment the stream opens hears nothing).
Speakers swallow what they are given, at once, or as fast as a real one plays it with `FAKE_SPEAKER=realtime`;
`FAKE_SPEAKER_OPENED` names a file written as an output stream opens (a test can wait for a reply to be playing).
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


def _script() -> str:
    """`FAKE_MICROPHONE`, or the first word in the file `FAKE_MICROPHONE_SCRIPT` names, read at every block (a
    test changes what the microphone hears while a stream is open)."""
    path = os.environ.get("FAKE_MICROPHONE_SCRIPT")
    if path:
        try:
            with open(path) as script:
                return (script.read().split() or ["silence"])[0]
        except OSError:
            return "silence"
    return os.environ.get("FAKE_MICROPHONE", "speech")


def _next_script() -> str | None:
    """A `FAKE_MICROPHONE_SCRIPT` file of several lines gives each stream that opens its first line, which it takes
    off (the last line stays): one script per take, in order. None for one line (read at every block)."""
    path = os.environ.get("FAKE_MICROPHONE_SCRIPT")
    try:
        with open(path or "") as script:
            lines = script.read().split()
    except OSError:
        return None
    if len(lines) < 2:
        return None
    with open(path or "", "w") as script:
        script.write("\n".join(lines[1:]) + "\n")
    return lines[0]


def _loud(script: str, played: int) -> bool:
    """`forever`: voice throughout; `speech`: ten blocks of voice first; `after:N`: N quiet blocks, then ten of
    voice (a person who starts talking a moment later); anything else is silence."""
    if script.startswith("after:"):
        wait = int(script.removeprefix("after:"))
        return wait <= played < wait + 10
    return script == "forever" or (script == "speech" and played < 10)


class RawInputStream:
    def __init__(self, *, blocksize: int, callback: Callable[[bytes, int, object, object], None], **_: Any) -> None:
        self._block, self._callback = blocksize, callback
        self._running = threading.Event()
        self._thread = threading.Thread(target=self._play, daemon=True)
        self._fixed: str | None = None

    def _play(self) -> None:
        voice, quiet = b"\x00\x20" * self._block, b"\x00\x00" * self._block
        played = voiced = 0
        while self._running.is_set():
            loud = _loud(self._fixed or _script(), played)
            self._callback(voice if loud else quiet, self._block, None, None)
            played, voiced = played + 1, voiced + loud
            if voiced == 10 and loud and (spoke := os.environ.get("FAKE_MICROPHONE_SPOKE")):
                with open(spoke, "a") as marker:
                    marker.write("spoke\n")
            time.sleep(0.02)

    def __enter__(self) -> RawInputStream:
        self._fixed = _next_script()
        self._running.set()
        self._thread.start()
        if opened := os.environ.get("FAKE_MICROPHONE_OPENED"):
            with open(opened, "a") as marker:
                marker.write("opened\n")
        return self

    def __exit__(self, *_: object) -> None:
        self._running.clear()
        if self._thread.is_alive():
            self._thread.join(timeout=5)

    # The wake listener drives the stream by hand (start, then abort and close).
    @property
    def active(self) -> bool:
        return self._running.is_set()

    def start(self) -> None:
        self.__enter__()

    def abort(self) -> None:
        self.__exit__()

    def close(self) -> None:
        self.__exit__()


class RawOutputStream:
    def __init__(self, *, samplerate: int = 16000, channels: int = 1, dtype: str = "int16", **_: Any) -> None:
        width = {"uint8": 1, "int16": 2, "int24": 3, "int32": 4}.get(dtype, 2)
        self._bytes_per_second = samplerate * channels * width
        self._aborted = threading.Event()

    def write(self, data: bytes) -> bool:
        if os.environ.get("FAKE_SPEAKER") == "realtime":
            self._aborted.wait(len(data) / self._bytes_per_second)
        return False

    def abort(self) -> None:
        self._aborted.set()

    def __enter__(self) -> RawOutputStream:
        if opened := os.environ.get("FAKE_SPEAKER_OPENED"):
            with open(opened, "a") as marker:
                marker.write("opened\n")
        return self

    def __exit__(self, *_: object) -> None:
        return None
