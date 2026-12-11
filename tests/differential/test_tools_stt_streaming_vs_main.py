"""Voice mode's live transcript (`stt.streaming: true`) exchanges the same websocket frames with each
provider as `main`'s, and gives the caller the same partial transcripts and the same final result.

One scripted websocket stand-in plays each vendor: it records the handshake (path, query, the headers that
carry the key) and every frame the client sends, and answers frames by their index with the events the
vendor's realtime API sends. `main`'s `open_streaming_session` runs in `main`'s environment, driven over a
line protocol (push a chunk, wait for a partial, finish); ours runs in this process. Compared per case:
whether a session opened and for which provider, the handshake, every client frame (JSON parsed; audio as
sent, so the 16 to 24 kHz resampling of the OpenAI wire is compared byte for byte), the partials the caller
saw in order, and the result envelope. Each step waits for the partial the previous server event produced,
so the exchange does not depend on thread timing.
"""

import array
import json
import math
import os
import queue
import subprocess
import threading
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from http import HTTPStatus
from pathlib import Path
from typing import Any

import pytest
from main_tree import launcher, requires_main
from tests.integration.test_tools_tts import context
from websockets.exceptions import ConnectionClosed
from websockets.http11 import Request, Response
from websockets.sync.server import Server, ServerConnection, serve

from hermes.tools.media.stt import open_stream

pytestmark = [pytest.mark.platforms("linux"), requires_main]

_MAIN = r'''
import json, sys, threading
from speech.transcription.streaming import open_streaming_session
lock = threading.Lock()
def say(**kw):
    with lock:
        print(json.dumps(kw), flush=True)
session = open_streaming_session(on_partial=lambda text: say(partial=text))
say(opened=session.provider if session is not None else None)
for line in sys.stdin:
    step = json.loads(line)
    if "rate" in step:
        session.set_input_rate(step["rate"])
    elif "push" in step:
        session.push_audio(bytes.fromhex(step["push"]))
    else:
        say(result=session.finalize(timeout=step["finish"]))
        break
'''
_KEYS = ("authorization", "xi-api-key")
_HANG_UP = {"hang": "up"}

Script = Callable[[int, Any], list[Any]]   # (index of the client frame, the frame) -> server events


def tone(seconds: float, rate: int) -> bytes:
    return array.array("h", (int(9000 * math.sin(i * 440 * 2 * math.pi / rate) + 1000 * math.sin(i / 3.7))
                             for i in range(int(seconds * rate)))).tobytes()


def chunks(pcm: bytes, size: int) -> list[bytes]:
    return [pcm[at:at + size] for at in range(0, len(pcm), size)]


@dataclass
class Vendor:
    """The websocket stand-in. `script(path)` answers each connection; `opening(path)` is sent on connect."""

    scripts: dict[str, Script] = field(default_factory=dict)
    openings: dict[str, list[Any]] = field(default_factory=dict)
    exchanges: list[dict[str, Any]] = field(default_factory=list)
    connections: list[ServerConnection] = field(default_factory=list)

    def __enter__(self) -> Vendor:
        def refuse(connection: ServerConnection, request: Request) -> Response | None:
            if request.path.startswith("/denied"):
                return connection.respond(HTTPStatus.UNAUTHORIZED, "Incorrect API key\n")
            return None
        self.server: Server = serve(self._handle, "127.0.0.1", 0, process_request=refuse)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.server.shutdown()
        for connection in self.connections:
            connection.close()
        self.thread.join()

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.server.socket.getsockname()[1]}"

    def _handle(self, connection: ServerConnection) -> None:
        self.connections.append(connection)
        request = connection.request
        assert request is not None
        path = request.path.split("?", 1)[0]
        frames: list[Any] = []
        self.exchanges.append({"path": request.path, "frames": frames, "headers": {
            k: v for k, v in request.headers.raw_items() if k.lower() in _KEYS}})
        script = next(s for prefix, s in self.scripts.items() if path.startswith(prefix))
        try:
            for event in next((o for prefix, o in self.openings.items() if path.startswith(prefix)), []):
                connection.send(json.dumps(event))
            for index, raw in enumerate(connection):
                frame = raw.hex() if isinstance(raw, bytes) else json.loads(raw)
                frames.append(frame)
                for event in script(index, frame):
                    if event is _HANG_UP:
                        connection.close()
                        return
                    connection.send(json.dumps(event))
        except ConnectionClosed:
            pass


class Main:
    """`main`'s session in its own process, one JSON line per step."""

    def __init__(self, home: Path, config: str, env: Mapping[str, str]) -> None:
        home.mkdir(parents=True, exist_ok=True)
        (home / "config.yaml").write_text(config)
        self.process = subprocess.Popen(
            [str(launcher()), "python", "-c", _MAIN], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, env={**os.environ, **env, "BENCH_HOME": str(home),
                                                     "BENCH_CWD": str(home)})
        self.lines: queue.Queue[dict[str, Any]] = queue.Queue()
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()
        self.opened = self._next("opened")

    def _read(self) -> None:
        assert self.process.stdout is not None
        for line in self.process.stdout:
            self.lines.put(json.loads(line))
        self.lines.put({"exited": self.process.wait()})

    def _next(self, key: str) -> Any:
        line = self.lines.get(timeout=60)
        if key not in line:
            assert self.process.stderr is not None
            raise AssertionError(f"main said {line}, expected {key}: {self.process.stderr.read()[-3000:]}")
        return line[key]

    def _send(self, step: dict[str, Any]) -> None:
        assert self.process.stdin is not None
        self.process.stdin.write(json.dumps(step) + "\n")
        self.process.stdin.flush()

    def rate(self, rate: int) -> None:
        self._send({"rate": rate})

    def push(self, chunk: bytes) -> None:
        self._send({"push": chunk.hex()})

    def partial(self) -> str:
        return self._next("partial")

    def finish(self, timeout: float) -> tuple[dict[str, Any], list[str]]:
        """The result, and the partials shown between the end of speech and the result."""
        self._send({"finish": timeout})
        late = []
        while "result" not in (line := self.lines.get(timeout=60)):
            late.append(line["partial"])
        self.close()
        return line["result"], late

    def close(self) -> None:
        if self.process.stdin is not None and not self.process.stdin.closed:
            self.process.stdin.close()
        self.process.wait(timeout=60)
        self.reader.join(timeout=60)


class Ours:
    def __init__(self, home: Path, config: str, env: Mapping[str, str]) -> None:
        self.ctx = context(home, config, env)
        self.partials: queue.Queue[str] = queue.Queue()
        self.rate_hz = 16000
        self.session = None
        self.config = config

    def start(self) -> Ours:
        self.session = open_stream(self.ctx, on_partial=self.partials.put, rate=self.rate_hz)
        self.opened = self.session.provider if self.session is not None else None
        return self

    def rate(self, rate: int) -> None:
        self.rate_hz = rate

    def push(self, chunk: bytes) -> None:
        assert self.session is not None
        self.session.feed(chunk)

    def partial(self) -> str:
        return self.partials.get(timeout=60)

    def finish(self, timeout: float) -> tuple[dict[str, Any], list[str]]:
        assert self.session is not None
        result = self.session.finish(timeout).to_dict()
        self.close()
        late = []
        while not self.partials.empty():
            late.append(self.partials.get_nowait())
        return result, late

    def close(self) -> None:
        if self.session is not None:
            self.session.close()


# A step: ("push", chunk), ("partial", None) to wait for the next one, ("finish", seconds) (which also
# collects the partials shown before the result).
Steps = list[tuple[str, Any]]


def _talk(side: Main | Ours, rate: int, steps: Steps) -> dict[str, Any]:
    seen: dict[str, Any] = {"opened": side.opened, "partials": []}
    if side.opened is None:
        side.close()
        return seen
    for kind, value in steps:
        if kind == "push":
            side.push(value)
        elif kind == "partial":
            seen["partials"].append(side.partial())
        else:
            seen["result"], late = side.finish(value)
            seen["partials"] += late
    return seen


def _openai(index: int, frame: Any) -> list[Any]:
    kind = frame.get("type")
    if kind == "input_audio_buffer.append" and index in (1, 3):
        return [{"type": "conversation.item.input_audio_transcription.delta", "delta": ["Hel", "lo there"][index > 1]}]
    if kind == "input_audio_buffer.commit":
        return [{"type": "conversation.item.input_audio_transcription.delta", "delta": ", friend"},
                {"type": "conversation.item.input_audio_transcription.completed",
                 "transcript": " Hello there, friend. "}]
    return []


def _openai_small(index: int, frame: Any) -> list[Any]:
    if frame.get("type") == "input_audio_buffer.commit":
        return [{"type": "error", "error": {"message": "Error committing input audio buffer: buffer too small."}}]
    return []


def _openai_refused(index: int, frame: Any) -> list[Any]:
    return [{"type": "error", "error": {"message": "Invalid model gpt-live-transcribe"}}] if index == 0 else []


def _xai(index: int, frame: Any) -> list[Any]:
    events = {0: [{"type": "transcript.partial", "text": "good", "is_final": False}],
              1: [{"type": "transcript.partial", "text": "good morning", "is_final": True}],
              2: [{"type": "transcript.partial", "text": "every", "is_final": False}],
              3: [{"type": "transcript.partial", "text": "everyone", "is_final": True, "speech_final": True}],
              4: [{"type": "transcript.partial", "text": "and", "is_final": False}]}
    if isinstance(frame, dict) and frame.get("type") == "audio.done":
        return [{"type": "transcript.partial", "text": "and you", "is_final": True},
                {"type": "transcript.done", "text": "ignored"}]
    return events.get(index, [])


def _xai_error(index: int, frame: Any) -> list[Any]:
    if index == 0:
        return [{"type": "transcript.partial", "text": "hm", "is_final": False}]
    return [{"type": "error", "message": "quota exceeded"}] if isinstance(frame, dict) else []


def _xai_stuck(index: int, frame: Any) -> list[Any]:
    return [{"type": "transcript.partial", "text": "waiting", "is_final": False}] if index == 0 else []


def _xai_hang_up(index: int, frame: Any) -> list[Any]:
    return [{"type": "transcript.partial", "text": "bye", "is_final": False}] if index == 0 else [_HANG_UP]


def _elevenlabs(index: int, frame: Any) -> list[Any]:
    if frame.get("commit"):
        return [{"message_type": "partial_transcript", "text": "the last words"},
                {"message_type": "committed_transcript", "text": "The last words."}]
    return {0: [{"message_type": "partial_transcript", "text": "first"}],
            2: [{"message_type": "committed_transcript", "text": "First part."},
                {"message_type": "committed_transcript_with_timestamps", "text": "First part.", "words": []}],
            3: [{"message_type": "partial_transcript", "text": "then"}]}.get(index, [])


def _elevenlabs_quiet(index: int, frame: Any) -> list[Any]:
    if frame.get("commit"):
        return [{"message_type": "insufficient_audio_activity"}]
    return [{"message_type": "partial_transcript", "text": "uh"}] if index == 0 else []


def _elevenlabs_auth(index: int, frame: Any) -> list[Any]:
    return [{"message_type": "auth_error", "error": "invalid api key"}] if index == 0 else []


def _cases(base: str) -> Iterator[tuple[str, str, dict[str, str], int, Steps]]:
    """(label, config, environment, input rate, steps)."""
    oa_env = {"OPENAI_API_KEY": "sk-live", "STT_OPENAI_BASE_URL": f"{base}/v1"}
    oa = "stt:\n  provider: openai\n  streaming: true\n"
    one = tone(0.25, 16000)
    pieces = chunks(tone(0.5, 16000), 1600)
    talk: Steps = [("push", pieces[0]), ("push", pieces[1]), ("partial", None), ("push", pieces[2]),
                   ("push", pieces[3]), ("partial", None), *[("push", p) for p in pieces[4:]], ("finish", 10)]
    yield "openai", oa, oa_env, 16000, talk
    yield ("openai-language-prompt", oa + "  language: de\n  prompt: Zyx and Qua\n", oa_env, 16000, talk)
    yield ("openai-whisper-language", oa + "  language: fr\n  openai:\n    streaming_model: gpt-4o-transcribe\n",
           oa_env, 16000, talk)
    mic48 = chunks(tone(0.5, 48000), 4801)
    yield ("openai-mic-48k", oa, oa_env, 48000, [("push", mic48[0]), ("push", mic48[1]), ("partial", None),
                                                 ("push", mic48[2]), ("push", mic48[3]), ("partial", None),
                                                 *[("push", p) for p in mic48[4:]], ("finish", 10)])
    mic44 = chunks(tone(0.3, 44100), 2205 * 2)
    yield ("openai-mic-44k", oa, oa_env, 44100, [("push", mic44[0]), ("push", mic44[1]), ("partial", None),
                                                 ("push", mic44[2]), ("push", mic44[3]), ("partial", None),
                                                 *[("push", p) for p in mic44[4:]], ("finish", 10)])
    yield "openai-nothing-said", oa, oa_env, 16000, [("finish", 10)]
    yield ("openai-buffer-too-small", oa.replace("provider: openai", "provider: openai") , {
        **oa_env, "STT_OPENAI_BASE_URL": f"{base}/small/v1"}, 16000, [("push", one[:200]), ("finish", 10)])
    yield ("openai-refused", oa, {**oa_env, "STT_OPENAI_BASE_URL": f"{base}/refused/v1"}, 16000,
           [("push", one), ("finish", 10)])
    yield ("openai-401", oa, {**oa_env, "STT_OPENAI_BASE_URL": f"{base}/denied/v1"}, 16000,
           [("push", one), ("finish", 10)])
    yield "openai-off", "stt:\n  provider: openai\n", oa_env, 16000, []
    yield "openai-no-key", oa, {"STT_OPENAI_BASE_URL": f"{base}/v1", "OPENAI_API_KEY": ""}, 16000, []

    xai = f"stt:\n  provider: xai\n  streaming: true\n  xai:\n    base_url: {base}/xai/v1\n"
    words = chunks(tone(0.3, 16000), 1600)
    xai_talk: Steps = [("push", words[0]), ("partial", None), ("push", words[1]), ("partial", None),
                       ("push", words[2]), ("partial", None), ("push", words[3]), ("partial", None),
                       ("push", words[4]), ("partial", None), ("push", words[5]), ("finish", 10)]
    yield "xai", xai, {"XAI_API_KEY": "xk-live"}, 16000, xai_talk
    yield ("xai-language-model", xai + "    model: grok-stt\n  language: es\n",
           {"XAI_API_KEY": "xk-live", "STT_XAI_MODEL": "grok-voice-x"}, 16000, xai_talk)
    yield ("xai-error", xai.replace("/xai/v1", "/xaierr/v1"), {"XAI_API_KEY": "xk-live"}, 16000,
           [("push", words[0]), ("partial", None), ("push", words[1]), ("finish", 10)])
    yield ("xai-stuck", xai.replace("/xai/v1", "/xaistuck/v1"), {"XAI_API_KEY": "xk-live"}, 16000,
           [("push", words[0]), ("partial", None), ("push", words[1]), ("finish", 1.5)])
    yield ("xai-hang-up", xai.replace("/xai/v1", "/xaibye/v1"), {"XAI_API_KEY": "xk-live"}, 16000,
           [("push", words[0]), ("partial", None), ("push", words[1]), ("finish", 10)])
    yield "xai-no-key", xai, {"XAI_API_KEY": ""}, 16000, []

    el = f"stt:\n  provider: elevenlabs\n  streaming: true\n  elevenlabs:\n    base_url: {base}/el/v1\n"
    el_talk: Steps = [("push", words[0]), ("partial", None), ("push", words[1]), ("push", words[2]),
                      ("partial", None), ("push", words[3]), ("partial", None), ("push", words[4]), ("finish", 10)]
    yield "elevenlabs", el, {"ELEVENLABS_API_KEY": "el-live"}, 16000, el_talk
    yield ("elevenlabs-language-code", el + "    language_code: spa\n", {"ELEVENLABS_API_KEY": "el-live"}, 16000,
           el_talk)
    yield ("elevenlabs-quiet", el.replace("/el/v1", "/elquiet/v1"), {"ELEVENLABS_API_KEY": "el-live"}, 16000,
           [("push", words[0]), ("partial", None), ("finish", 10)])
    yield ("elevenlabs-auth", el.replace("/el/v1", "/elauth/v1"), {"ELEVENLABS_API_KEY": "el-live"}, 16000,
           [("push", words[0]), ("finish", 10)])
    yield ("elevenlabs-unreachable", el.replace(base, "http://127.0.0.1:9"), {"ELEVENLABS_API_KEY": "el-live"},
           16000, [("push", words[0]), ("finish", 10)])
    yield "local-has-no-live-wire", "stt:\n  provider: local_command\n  streaming: true\n", {
        "HERMES_LOCAL_STT_COMMAND": "whisper {input_path}"}, 16000, []


def _routes(vendor: Vendor) -> None:
    vendor.scripts.update({"/v1/": _openai, "/small/": _openai_small, "/refused/": _openai_refused,
                           "/xai/": _xai, "/xaierr/": _xai_error, "/xaistuck/": _xai_stuck, "/xaibye/": _xai_hang_up,
                           "/el/": _elevenlabs, "/elquiet/": _elevenlabs_quiet, "/elauth/": _elevenlabs_auth})
    created = [{"type": "transcript.created", "id": "t1"}]
    vendor.openings.update({"/xai/": created, "/xaierr/": created, "/xaistuck/": created, "/xaibye/": created,
                            "/el/": [{"message_type": "session_started", "session_id": "s1"}]})


def _live_threads() -> list[str]:
    return [t.name for t in threading.enumerate() if t.name.startswith("stt-live")]


def test_live_transcription_as_main(tmp_path: Path) -> None:
    differences = []
    with Vendor() as vendor:
        _routes(vendor)
        for label, config, env, rate, steps in _cases(vendor.base):
            env = {"PATH": os.environ["PATH"], "HERMES_LOCAL_STT_LANGUAGE": "", **env}
            sides = {}
            for name, make in (("main", Main), ("ours", Ours)):
                side = make(tmp_path / name / label, config, env)
                if isinstance(side, Ours):
                    side.rate(rate)
                    side.start()
                elif side.opened is not None and rate != 16000:
                    side.rate(rate)
                seen = _talk(side, rate, steps)
                seen["exchanges"], vendor.exchanges[:] = list(vendor.exchanges), []
                sides[name] = seen
            assert not _live_threads(), (label, _live_threads())
            if sides["main"] != sides["ours"]:
                differences.append(f"{label}:\n  main: {json.dumps(sides['main'])[:3000]}\n"
                                   f"  ours: {json.dumps(sides['ours'])[:3000]}")
    assert not differences, "\n".join(differences)
