"""One local model per client. A slow load never holds the connection lock."""

import threading
from collections.abc import Generator
from contextlib import contextmanager
from typing import Any

from hermes.core.units import Seconds


class LocalModels:
    """Serialize access to the native decoder. While a take runs, its thread owns the
    mapping. Disconnect and an idle timer can only release a parked model, leaving
    an active take to finish and discard its model on return.
    """

    def __init__(self) -> None:
        self._decoder = threading.Lock()
        self._guard = threading.Lock()
        self._closed = False
        self._models: dict[str, Any] = {}
        self._expiry: threading.Timer | None = None

    def _expire(self) -> None:
        with self._guard:
            # A timeout that raced with the next take cannot evict its successor.
            if self._expiry is threading.current_thread():
                self._models = {}
                self._expiry = None

    def _cancel(self) -> None:
        if self._expiry is not None:
            self._expiry.cancel()
            self._expiry = None

    @contextmanager
    def borrow(self, idle_seconds: Seconds) -> Generator[dict[str, Any]]:
        with self._decoder:
            with self._guard:
                self._cancel()
                models, self._models = self._models, {}
            try:
                yield models
            finally:
                with self._guard:
                    if models and not self._closed:
                        self._models = models
                        if idle_seconds > 0:
                            timer = threading.Timer(min(idle_seconds, threading.TIMEOUT_MAX), self._expire)
                            timer.daemon = True
                            timer.name = "hermes-whisper-idle"
                            self._expiry = timer
                            timer.start()

    def close(self) -> None:
        with self._guard:
            self._cancel()
            self._closed = True
            self._models = {}
