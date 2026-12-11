"""A live transcription's lifecycle against a local websocket stand-in: what the comparison with `main` cannot
pin down because it depends on when the server answers. Closing mid-utterance closes the socket and stops
both threads; a renderer that raises does not lose the transcript; audio the server never accepted is not
sent; every session ends with no `stt-live` thread left."""

import contextlib
import json
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.integration.test_tools_tts import context
from websockets.exceptions import ConnectionClosed
from websockets.sync.server import ServerConnection, serve

from hermes.tools.media.stt import Phase, open_stream

Handler = Callable[[ServerConnection], None]


@pytest.fixture
def server() -> Iterator[Callable[[Handler], str]]:
    """`start(handler) -> base URL`; every connection is closed and the server stopped afterwards."""
    servers, connections = [], []

    def start(handler: Handler) -> str:
        def tracked(connection: ServerConnection) -> None:
            connections.append(connection)
            with contextlib.suppress(ConnectionClosed):
                handler(connection)
        running = serve(tracked, "127.0.0.1", 0)
        thread = threading.Thread(target=running.serve_forever, daemon=True)
        thread.start()
        servers.append((running, thread))
        return f"http://127.0.0.1:{running.socket.getsockname()[1]}"
    yield start
    for running, thread in servers:
        running.shutdown()
        thread.join()
    for connection in connections:
        connection.close()


def _xai(tmp_path: Path, base: str) -> Any:
    config = f"stt:\n  provider: xai\n  streaming: true\n  xai:\n    base_url: {base}/v1\n"
    return context(tmp_path / "home", config, {"XAI_API_KEY": "xk"})


def _live() -> list[str]:
    return [t.name for t in threading.enumerate() if t.name.startswith("stt-live")]


def test_close_mid_utterance_closes_the_socket(tmp_path: Path, server: Callable[[Handler], str]) -> None:
    got_audio, closed = threading.Event(), threading.Event()

    def handler(connection: ServerConnection) -> None:
        connection.send(json.dumps({"type": "transcript.created"}))
        try:
            for _ in connection:
                got_audio.set()
        finally:
            closed.set()
    session = open_stream(_xai(tmp_path, server(handler)))
    assert session is not None
    session.feed(b"\x01\x00" * 800)
    assert got_audio.wait(10)
    assert session.phase is Phase.LISTENING
    session.close()
    assert closed.wait(10)
    assert session.phase is Phase.DONE and not _live()
    assert session.finish(1).error == "cancelled"


def test_a_raising_renderer_keeps_the_transcript(tmp_path: Path, server: Callable[[Handler], str]) -> None:
    heard = threading.Event()

    def handler(connection: ServerConnection) -> None:
        connection.send(json.dumps({"type": "transcript.created"}))
        for raw in connection:
            if isinstance(raw, bytes):
                connection.send(json.dumps({"type": "transcript.partial", "text": "hello", "is_final": True}))
                heard.set()
            else:
                connection.send(json.dumps({"type": "transcript.done"}))

    def renderer(text: str) -> None:
        raise RuntimeError("the screen went away")
    with open_stream(_xai(tmp_path, server(handler)), on_partial=renderer) as session:
        assert session is not None
        session.feed(b"\x01\x00" * 800)
        assert heard.wait(10)   # the audio went out, so the server had accepted it before speech ended
        result = session.finish(10)
    assert (result.success, result.transcript, session.partial) == (True, "hello", "hello")
    assert not _live()


def test_audio_before_the_server_accepts_it_is_not_sent(tmp_path: Path, server: Callable[[Handler], str]) -> None:
    frames: list[Any] = []

    def handler(connection: ServerConnection) -> None:
        for raw in connection:   # `transcript.created` only once speech has ended
            frames.append(raw)
            if not isinstance(raw, bytes):
                connection.send(json.dumps({"type": "transcript.created"}))
                connection.send(json.dumps({"type": "transcript.done"}))
    with open_stream(_xai(tmp_path, server(handler))) as session:
        assert session is not None
        session.feed(b"\x01\x00" * 800)
        result = session.finish(10)
    assert (result.success, result.transcript) == (True, "")
    assert frames == [json.dumps({"type": "audio.done"})]
    assert not _live()
