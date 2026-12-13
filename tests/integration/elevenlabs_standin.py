"""A local stand-in for ElevenLabs' endpoints (Sound Effects' `POST /v1/sound-generation`, Music's `/v1/music/*`),
on a loopback port.

Each request is answered by the next queued reply (`reply(status, body, headers)`); with none queued it
answers 200 with `audio`. Every request is recorded in `requests` (method, path, query, the `xi-api-key`
and `accept` headers, the body: JSON as parsed; a multipart form as its fields in order and its files by name,
type, size and SHA-256, since the boundary differs per client). The bytes builders make the containers the plugins
offer with known playing lengths, Music's multipart/mixed song reply and a ZIP of stems.
"""

import email.parser
import email.policy
import hashlib
import io
import json
import struct
import threading
import wave
import zipfile
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse


class ElevenLabsStandIn:
    def __init__(self, audio: bytes = b"") -> None:
        self.audio = audio
        self.lock = threading.Lock()
        self.requests: list[dict[str, Any]] = []
        self.replies: deque[tuple[int, bytes, dict[str, str]]] = deque()
        self.gate: threading.Event | None = None  # set: every answer waits until it is set (a long generation)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def reply(self, status: int, body: bytes | dict, headers: dict[str, str] | None = None) -> None:
        data = json.dumps(body).encode() if isinstance(body, dict) else body
        with self.lock:
            self.replies.append((status, data, headers or {}))

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        standin = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_: object) -> None:
                pass

            def do_GET(self) -> None:
                self.do_POST("GET")

            def do_POST(self, method: str = "POST") -> None:
                length = int(self.headers.get("content-length") or 0)
                raw = self.rfile.read(length)
                url = urlparse(self.path)
                ctype = self.headers.get("content-type") or ""
                body = form(ctype, raw) if ctype.startswith("multipart/") else json.loads(raw) if raw else None
                with standin.lock:
                    standin.requests.append({
                        "method": method, "path": url.path, "query": parse_qs(url.query),
                        "key": self.headers.get("xi-api-key"), "accept": self.headers.get("accept"),
                        "body": body})
                    status, body, headers = (standin.replies.popleft() if standin.replies
                                             else (200, standin.audio, {"content-type": "audio/mpeg"}))
                    gate = standin.gate
                if gate is not None:
                    gate.wait(60)
                self.send_response(status)
                for name, value in headers.items():
                    self.send_header(name, value)
                if "content-length" not in {n.lower() for n in headers}:
                    self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        return Handler


def wav(seconds: float, rate: int = 48000, channels: int = 2) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(channels)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(b"\x00\x00" * channels * round(seconds * rate))
    return buffer.getvalue()


def mp3(frames: int, delay: int = 576, padding: int = 1575) -> bytes:
    """An ID3v2 tag, a LAME `Info` frame recording *delay* and *padding*, then *frames* MPEG-1 Layer III frames
    at 128 kbit/s and 44.1 kHz (417 bytes, 1152 samples each)."""
    header = b"\xff\xfb\x90\x00"
    size = 144 * 128000 // 44100
    tag = b"ID3\x04\x00\x00\x00\x00\x00\x0a" + bytes(10)
    lame = b"LAME3.100" + bytes(12) + bytes([delay >> 4, (delay & 0xF) << 4 | padding >> 8, padding & 0xFF])
    info = header + bytes(32) + b"Info" + struct.pack(">II", 0x0F, frames) + struct.pack(">I", 0) + bytes(104) + lame
    return tag + info + bytes(size - len(info)) + (header + b"\x55" * (size - 4)) * frames


def ogg_page(granule: int, packets: list[bytes], flags: int = 0) -> bytes:
    lacing = bytes(len(p) for p in packets)  # each packet under 255 bytes: one segment
    return (b"OggS\x00" + bytes([flags]) + struct.pack("<qIII", granule, 1, 0, 0) + bytes([len(packets)])
            + lacing + b"".join(packets))


def opus(samples: int, pre_skip: int = 312, offset: int = 0) -> bytes:
    """Ogg Opus: the two header pages, then 20 ms CELT packets on two pages whose granules count *offset*,
    the pre-skip and the audio."""
    head = b"OpusHead\x01\x02" + struct.pack("<HIhB", pre_skip, 48000, 0, 0)
    count = -(-(samples + pre_skip) // 960)
    half = count // 2
    packet = b"\xfc" + bytes(39)
    return (ogg_page(0, [head], 2) + ogg_page(0, [b"OpusTags" + bytes(8)])
            + ogg_page(offset + half * 960, [packet] * half)
            + ogg_page(offset + samples + pre_skip, [packet] * (count - half), 4))


def form(ctype: str, raw: bytes) -> dict[str, list[Any]]:
    """A multipart/form-data body as `{"fields": [[name, value], ...], "files": [{field, name, type, size,
    sha256}, ...]}`, both in the order sent."""
    message = email.parser.BytesParser(policy=email.policy.HTTP).parsebytes(
        b"content-type: " + ctype.encode() + b"\r\n\r\n" + raw)
    fields: list[Any] = []
    files: list[Any] = []
    for part in message.iter_parts():
        payload = part.get_payload(decode=True)
        data = payload if isinstance(payload, bytes) else b""
        name = part.get_param("name", header="content-disposition")
        if (filename := part.get_filename()) is not None:
            files.append({"field": name, "name": filename, "type": part.get_content_type(), "size": len(data),
                          "sha256": hashlib.sha256(data).hexdigest()})
        else:
            fields.append([name, data.decode()])
    return {"fields": fields, "files": files}


def song(metadata: dict[str, Any], audio: bytes, boundary: str = "elevenlabs-standin") -> tuple[bytes, dict[str, str]]:
    """`/v1/music/detailed`'s answer: a JSON part, then the audio part; with its content type."""
    body = (f"--{boundary}\r\nContent-Type: application/json\r\n\r\n".encode() + json.dumps(metadata).encode()
            + f"\r\n--{boundary}\r\nContent-Type: audio/mpeg\r\nContent-Disposition: attachment; "
              f"filename=\"song.mp3\"\r\n\r\n".encode() + audio + f"\r\n--{boundary}--\r\n".encode())
    return body, {"content-type": f"multipart/mixed; boundary={boundary}"}


def archive(members: dict[str, bytes]) -> bytes:
    """A ZIP holding *members* (name -> bytes), as stem separation answers."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as out:
        for name, data in members.items():
            out.writestr(name, data)
    return buffer.getvalue()
