"""Audio files after synthesis: ffmpeg, containers, long-form chunks and delivery under a platform's cap.

ffmpeg runs through the tools' one spawn primitive with the allowlisted child environment (TS12), so
no credential of this process reaches it.
"""
from __future__ import annotations

import contextlib
import os
import re
import shlex
import struct
import tempfile
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.core import platform
from hermes.tools.media.tts._settings import FALLBACK_MAX_CHARS, positive_int, section

if TYPE_CHECKING:   # the spawn machinery loads when a tool first runs, not when availability is asked
    from hermes.model import Cancel
    from hermes.tools.exec._spawn import Finished

# The Ogg/Opus encoding voice bubbles expect (Telegram and the like).
OPUS_VOICE = ("-acodec", "libopus", "-ac", "1", "-b:a", "48k", "-vbr", "on", "-application", "voip",
              "-compression_level", "10")
_MB = 1024 * 1024
_PLATFORM_CAPS = {"discord": 10 * _MB, "telegram": 50 * _MB}


@dataclass(frozen=True, slots=True)
class Tool:
    """A helper binary and how to run it: allowlisted environment, the call's stop signal."""

    path: str
    environ: Mapping[str, str]
    cancel: Cancel

    def run(self, args: Sequence[str], timeout: float = 30.0) -> Finished:
        from hermes.tools.exec._spawn import run

        return run([self.path, *args], cwd=tempfile.gettempdir(), env=self.environ, timeout=timeout,
                   stop=lambda: self.cancel.is_set, merge=False)


def find_tool(name: str, environ: Mapping[str, str], cancel: Cancel) -> Tool | None:
    """*name* on the child's PATH (which also holds the usual system prefixes)."""
    from hermes.tools.exec import child_environ

    child = child_environ(environ)
    found = platform.which(name, platform.Search.for_child(child, parent=environ))
    return Tool(found, child, cancel) if found else None


def remove(path: str | os.PathLike[str] | None) -> None:
    if path:
        with contextlib.suppress(OSError):
            os.remove(path)


def wav_from_pcm(pcm: bytes, rate: int = 24000, channels: int = 1, width: int = 2) -> bytes:
    """Signed little-endian PCM (Gemini's L16) behind a minimal RIFF/WAVE header."""
    align = channels * width
    fmt = struct.pack("<4sIHHIIHH", b"fmt ", 16, 1, channels, rate, rate * align, align, width * 8)
    data = struct.pack("<4sI", b"data", len(pcm))
    return struct.pack("<4sI4s", b"RIFF", 4 + len(fmt) + len(data) + len(pcm), b"WAVE") + fmt + data + pcm


def wav_sidecar(output: str) -> str:
    """Where a WAV-native engine writes before conversion to *output*'s container."""
    return output if output.endswith(".wav") else output.rsplit(".", 1)[0] + ".wav"


def finish_wav(wav: str, output: str, ffmpeg: Tool | None) -> str:
    """Move an engine's WAV into *output*'s container; without ffmpeg the WAV is renamed (it still plays)."""
    if wav == output:
        return output
    if ffmpeg is None:
        os.replace(wav, output)
        return output
    done = ffmpeg.run(["-i", wav, "-y", "-loglevel", "error", output])
    if done.returncode != 0:
        raise RuntimeError(f"ffmpeg conversion failed: {done.stderr.decode('utf-8', 'ignore')[:300]}")
    remove(wav)
    return output


def write_wav_as(wav: bytes, output: str, ffmpeg: Tool | None) -> str:
    """Write in-memory WAV as *output*'s container (`.ogg` forced to Opus: ffmpeg's default is Vorbis)."""
    if output.lower().endswith(".wav") or ffmpeg is None:
        Path(output).write_bytes(wav)
        return output
    fd, scratch = tempfile.mkstemp(suffix=".wav")
    with os.fdopen(fd, "wb") as handle:
        handle.write(wav)
    try:
        opus = OPUS_VOICE if output.lower().endswith(".ogg") else ()
        done = ffmpeg.run(["-i", scratch, *opus, "-y", "-loglevel", "error", output])
        if done.returncode != 0:
            raise RuntimeError(f"ffmpeg conversion failed: {done.stderr.decode('utf-8', 'ignore')[:300]}")
    finally:
        remove(scratch)
    return output


def to_opus(source: str, ffmpeg: Tool | None, output: str | None = None) -> str | None:
    """Transcode to Ogg/Opus at *output* (default: beside *source*); in place goes through a sidecar so a
    failed run never truncates the source. None when ffmpeg is missing or fails."""
    if ffmpeg is None:
        return None
    target = output or source.rsplit(".", 1)[0] + ".ogg"
    in_place = os.path.abspath(source) == os.path.abspath(target)
    work = target + ".tmp.ogg" if in_place else target
    done = ffmpeg.run(["-v", "error", "-y", "-i", source, *OPUS_VOICE, "-f", "ogg", work])
    if done.returncode == 0 and os.path.isfile(work) and os.path.getsize(work) > 0:
        if in_place:
            os.replace(work, target)
        return target
    remove(work)
    return None


def sniff(head: bytes) -> str | None:
    """The audio container *head* (the first 12 bytes) opens, or None."""
    if head[4:8] == b"ftyp":
        return "m4a" if head[8:12].lower() in (b"m4a ", b"m4b ") else "mp4"
    for magic, name in ((b"OggS", "ogg"), (b"fLaC", "flac"), (b"ID3", "mp3")):
        if head.startswith(magic):
            return name
    if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return "wav"
    if len(head) >= 2 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0:
        return "aac" if head[1] & 0xF6 == 0xF0 else "mp3"   # one sync word; the layer bits tell them apart
    return "webm" if head.startswith(b"\x1a\x45\xdf\xa3") else None


def repair_ogg(path: str, ffmpeg: Tool | None) -> str:
    """A `.ogg` path holding MP3 or WAV bytes plays as a 0-second bubble: transcode it in place, else
    rename it to its real extension."""
    if not path.endswith(".ogg"):
        return path
    try:
        with open(path, "rb") as handle:
            real = sniff(handle.read(12))
    except OSError:
        return path
    if real in (None, "ogg"):
        return path
    if repaired := to_opus(path, ffmpeg, path):
        return repaired
    honest = f"{path[:-4]}.{real}"
    try:
        os.replace(path, honest)
    except OSError:
        return path
    return honest


def split_text(text: str, cap: int) -> list[str]:
    """Pieces of at most *cap* characters, cut at sentence ends, then words, then hard; nothing dropped
    beyond whitespace runs."""
    cap = cap if cap > 0 else FALLBACK_MAX_CHARS
    flat = " ".join(text.split())
    if len(flat) <= cap:
        return [flat] if flat else []
    pieces: list[str] = []
    for sentence in filter(None, (s.strip() for s in re.split(r"(?<=[.!?;:,])\s+", flat))):
        pieces.extend([sentence] if len(sentence) <= cap else _pack(sentence.split(), cap, hard=True))
    return _pack(pieces, cap)


def _pack(pieces: list[str], cap: int, hard: bool = False) -> list[str]:
    chunks: list[str] = []
    current = ""
    for piece in pieces:
        if hard and len(piece) > cap:
            chunks.extend([current] if current else [])
            chunks.extend(piece[i:i + cap] for i in range(0, len(piece), cap))
            current = ""
            continue
        joined = f"{current} {piece}".strip()
        if current and len(joined) > cap:
            chunks.append(current)
            current = piece
        else:
            current = joined
    return [*chunks, current] if current else chunks


@dataclass(frozen=True, slots=True)
class Delivery:
    """A destination's upload limit; chunks are packed under `target` and checked against `max_bytes`."""

    platform: str
    max_bytes: int
    ratio: float = 0.85

    @property
    def target(self) -> int:
        return max(1, int(self.max_bytes * self.ratio))

    @classmethod
    def of(cls, platform_name: str, tts: Mapping[str, Any]) -> Delivery:
        key = (platform_name or "default").strip().lower() or "default"
        override = {k: v for k, v in section(section(tts, "delivery_profiles"), key).items() if v is not None}
        cap = positive_int(override.get("max_file_bytes", _PLATFORM_CAPS.get(key))) or 10 * _MB
        ratio = override.get("safety_ratio", 0.85)
        if isinstance(ratio, bool) or not isinstance(ratio, (int, float)) or not 0 < ratio <= 1:
            ratio = 0.85
        return cls(key, cap, float(ratio))

    def to_json(self) -> dict[str, Any]:
        return {"platform": self.platform, "max_file_bytes": self.max_bytes, "target_file_bytes": self.target}


def _groups(paths: list[str], delivery: Delivery) -> list[list[str]]:
    """Consecutive chunks under the target size; a suffix change starts a group (no concat-copy across)."""
    groups: list[list[str]] = []
    size, suffix = 0, ""
    for path in paths:
        here, kind = os.path.getsize(path), Path(path).suffix.lower()
        if groups and groups[-1] and (size + here > delivery.target or kind != suffix):
            groups.append([])
            size = 0
        if not groups:
            groups.append([])
        groups[-1].append(path)
        size, suffix = size + here, kind
    return groups


def concat(paths: list[str], output: Path, ffmpeg: Tool | None, voice: bool) -> str | None:
    """Join encoded chunks with ffmpeg (never by bytes): Opus re-encoded, matching MP3 frames copied."""
    if ffmpeg is None:
        return None
    listing = output.with_name(f".{output.name}.{uuid.uuid4().hex}.concat.txt")
    scratch = output.with_name(f".{output.stem}.{uuid.uuid4().hex}.combining{output.suffix}")
    try:
        listing.write_text("".join(f"file {shlex.quote(os.path.abspath(p))}\n" for p in paths), encoding="utf-8")
        args = ["-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(listing), "-vn"]
        if voice or output.suffix.lower() in (".ogg", ".opus"):
            args += ["-c:a", "libopus", "-ac", "1", "-b:a", "64k", "-vbr", "off"]
        elif output.suffix.lower() == ".mp3" and all(p.lower().endswith(".mp3") for p in paths):
            args += ["-c:a", "copy"]
        done = ffmpeg.run([*args, str(scratch)], timeout=120)
        if done.returncode == 0 and scratch.is_file() and scratch.stat().st_size > 0:
            os.replace(scratch, output)
            return str(output)
    except OSError:
        pass
    finally:
        remove(listing)
        remove(scratch)
    return None


def deliver(paths: list[str], base: Path, delivery: Delivery, ffmpeg: Tool | None,
            voice: bool) -> tuple[list[str], bool]:
    """Final files for encoded *paths*: groups combined under the cap (an over-cap result split in half and
    retried, a failed combine keeps its parts), renamed `<base>` or `<base>.partNN`. Raises ValueError
    when a single chunk is over the hard limit."""
    for path in paths:
        if (size := os.path.getsize(path)) > delivery.max_bytes:
            raise ValueError(f"Final-encoded TTS chunk exceeds {delivery.platform} delivery limit "
                             f"({size} > {delivery.max_bytes} bytes): {path}")
    combined: list[str] = []

    def emit(group: list[str]) -> list[str]:
        if len(group) == 1:
            return group
        scratch = base.with_name(f".{base.stem}.delivery{len(combined) + 1:03d}.{uuid.uuid4().hex}{base.suffix}")
        if (joined := concat(group, scratch, ffmpeg, voice)) is None:
            return group
        combined.append(joined)
        if os.path.getsize(joined) <= delivery.max_bytes:
            return [joined]
        remove(joined)
        half = max(1, len(group) // 2)
        return emit(group[:half]) + emit(group[half:])

    packed = [path for group in _groups(paths, delivery) for path in emit(group)]
    final: list[str] = []
    for index, source in enumerate(packed, start=1):
        target = base if len(packed) == 1 else base.with_name(f"{base.stem}.part{index:02d}"
                                                              f"{Path(source).suffix or base.suffix}")
        if os.path.abspath(source) != os.path.abspath(target):
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(source, target)
        if target.stat().st_size > delivery.max_bytes:
            raise ValueError(f"Final TTS deliverable exceeds {delivery.platform} delivery limit: {target}")
        final.append(str(target))
    return final, bool(set(combined) & set(packed))
