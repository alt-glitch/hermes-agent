"""What the bot writes into a room, beyond a message's text: relations, reaction controls, files.

A reply names the message it answers (`m.in_reply_to`); inside a thread it is an `m.thread`
relation to the root with the reply fallback pointing at the answered message, or at the root
(`main`'s shape, `is_falling_back` set). Matrix has no buttons: `main` offered choices as
reactions the bot seeds on its own message (✅ once, 🌀 session, ♾️ always, ❌ deny or cancel, keycaps
for other choices) with a legend in the text; a user's reaction with one of them is the press.
A file is uploaded to the content repository and sent as `m.image`, `m.video`, `m.audio` or
`m.file`; a voice message is Ogg/Opus (transcoded with ffmpeg when it is not) carrying the MSC3245
voice flag, its duration and a 30-bar waveform, so Element draws a voice bubble.
"""
from __future__ import annotations

import array
import contextlib
import logging
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from hermes.gateway.types import Buttons, MediaKind

log = logging.getLogger("hermes.gateway.platforms.matrix")

MSGTYPES = {MediaKind.IMAGE: "m.image", MediaKind.VIDEO: "m.video", MediaKind.AUDIO: "m.audio",
            MediaKind.VOICE: "m.audio", MediaKind.DOCUMENT: "m.file", MediaKind.STICKER: "m.image"}
CHOICE_EMOJI = {"once": "✅", "approve": "✅", "session": "🌀", "always": "♾️", "deny": "❌", "cancel": "❌"}
KEYCAPS = (*(f"{d}️⃣" for d in "123456789"), "\U0001f51f", "\U0001f170️", "\U0001f171️")
APPROVAL_INTRO = "You can also click the reaction to approve:"          # platform.matrix.approval.legend_intro
APPROVAL_LEGEND = {"once": "✅ = approve once", "session": "🌀 = approve for this session",
                   "always": "♾️ = approve always", "deny": "❎ = deny"}  # platform.matrix.approval.legend_*
REACT_CHOICE = "React to choose."                                       # platform.matrix.picker.react_choice
WAVEFORM_BARS = 30


def relate(content: dict[str, Any], reply_to: str | None, thread: str | None) -> dict[str, Any]:
    if reply_to:
        content["m.relates_to"] = {"m.in_reply_to": {"event_id": reply_to}}
    if thread:
        relation = content.get("m.relates_to", {})
        relation.update({"rel_type": "m.thread", "event_id": thread, "is_falling_back": True})
        relation.setdefault("m.in_reply_to", {"event_id": reply_to or thread})
        content["m.relates_to"] = relation
    return content


def controls(buttons: Buttons) -> tuple[str, dict[str, str]]:
    """The legend for the text and the emoji -> button data the bot's reactions stand for."""
    choices: dict[str, str] = {}
    lines: list[str] = []
    spare = iter(KEYCAPS)
    flat = [button for row in buttons for button in row]
    approval = bool(flat) and all(b.data.startswith("ea:") for b in flat)
    for button in flat:
        choice = button.data.split(":")[1] if button.data.count(":") >= 1 else ""
        emoji = CHOICE_EMOJI.get(choice)
        if emoji is None or emoji in choices:
            emoji = next((e for e in spare if e not in choices), None)
            if emoji is None:
                break
        choices[emoji] = button.data
        if approval and choice in APPROVAL_LEGEND:
            lines.append(APPROVAL_LEGEND[choice])
        else:
            lines.append(f"{emoji} {re.sub(r'^[^\w]+', '', button.label) or button.label}")   # its own emoji
    if not lines:
        return "", choices
    legend = f"\n\n{APPROVAL_INTRO}\n" + "\n".join(lines) if approval else "\n\n" + "\n".join(lines) + \
        f"\n\n{REACT_CHOICE}"
    return legend, choices


def key(emoji: str) -> str:
    """A reaction key compared without its emoji presentation selector (clients differ)."""
    return emoji.replace("️", "")


# --- voice ------------------------------------------------------------------------------------------


def voice_file(path: Path) -> tuple[bytes, str, dict[str, Any]] | None:
    """Ogg/Opus bytes for a voice bubble, the name to give them, and the audio metadata; None
    when the file is not Ogg/Opus and cannot be transcoded."""
    from hermes.core.platform import which

    ffmpeg = which("ffmpeg")
    source = path
    made: str | None = None
    if path.suffix.lower() not in (".ogg", ".oga", ".opus"):
        if ffmpeg is None:
            return None
        handle, made = tempfile.mkstemp(suffix=".ogg")
        os.close(handle)
        if _run([ffmpeg, "-y", "-loglevel", "error", "-i", str(path), "-c:a", "libopus", "-b:a", "48k", made],
                30) is None:
            with contextlib.suppress(OSError):
                os.unlink(made)
            return None
        source = Path(made)
    try:
        data = source.read_bytes()
        meta: dict[str, Any] = {}
        seconds = _duration(source, which("ffprobe"))
        if seconds:
            meta["duration"] = int(seconds * 1000)
        if ffmpeg is not None and (bars := _waveform(source, ffmpeg)):
            meta["waveform"] = bars
        return data, path.with_suffix(".ogg").name if made else path.name, meta
    finally:
        if made:
            with contextlib.suppress(OSError):
                os.unlink(made)


def _run(command: list[str], timeout: int) -> bytes | None:
    try:
        done = subprocess.run(command, capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout if done.returncode == 0 else None


def _duration(path: Path, ffprobe: str | None) -> float | None:
    if ffprobe is None:
        return None
    out = _run([ffprobe, "-v", "error", "-show_entries", "format=duration", "-of",
                "default=noprint_wrappers=1:nokey=1", str(path)], 10)
    try:
        return float((out or b"").decode().strip() or 0) or None
    except ValueError:
        return None


def _waveform(path: Path, ffmpeg: str) -> list[int]:
    """Peaks of 30 equal slices of the mono 8 kHz signal, scaled to 0..1024 (MSC1767)."""
    raw = _run([ffmpeg, "-v", "error", "-i", str(path), "-ac", "1", "-ar", "8000", "-f", "s16le", "-"], 15)
    if not raw:
        return []
    samples = array.array("h")
    samples.frombytes(raw[: len(raw) // 2 * 2])
    if sys.byteorder != "little":
        samples.byteswap()
    count = len(samples)
    if not count:
        return []
    bars = []
    for i in range(WAVEFORM_BARS):
        start = i * count // WAVEFORM_BARS
        peak = max(abs(v) for v in samples[start:max(start + 1, (i + 1) * count // WAVEFORM_BARS)])
        bars.append(min(1024, int(peak / 32767 * 1024)))
    return bars
