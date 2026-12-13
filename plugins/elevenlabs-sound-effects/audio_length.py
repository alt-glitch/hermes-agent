"""How long the audio ElevenLabs returned plays, read from its bytes.

ElevenLabs can return more than was asked for (live: a 1 s loop came back 1.5 s long, 2 s loops 2.25 s), so
the tool reports the file it saved, not the request. One reader per container the plugin offers:

- MP3: MPEG frames counted from the first run of three consistent headers, minus the encoder delay and
  padding a LAME `Info`/`Xing` frame records (what decoders drop).
- WAV: the `data` chunk over the `fmt ` byte rate; a streamed size (0 or 0xFFFFFFFF) means the bytes that follow.
- Ogg Opus: the last granule minus the start offset and the pre-skip (RFC 7845).

The answer is None for anything unreadable, and for a length the bytes cannot hold (a corrupt header). These
readers never raise and run no program (no ffprobe): the length is a courtesy, the sound is already saved.
"""

import struct
from collections.abc import Callable, Iterator

# Bitrates (kbit/s) by (MPEG-1?, layer), indexed by the header's bitrate field.
_KBPS = {
    (True, 1): (0, 32, 64, 96, 128, 160, 192, 224, 256, 288, 320, 352, 384, 416, 448),
    (True, 2): (0, 32, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 384),
    (True, 3): (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320),
    (False, 1): (0, 32, 48, 56, 64, 80, 96, 112, 128, 144, 160, 176, 192, 224, 256),
    (False, 2): (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160),
    (False, 3): (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160),
}
# Sample rates by the header's version field (3 MPEG-1, 2 MPEG-2, 0 MPEG-2.5; 1 is reserved).
_RATES = {3: (44100, 48000, 32000), 2: (22050, 24000, 16000), 0: (11025, 12000, 8000)}
# How far past the ID3 tag the first frame may start: encoders put it right there, and a junk response
# would otherwise cost seconds of scanning.
_SEARCH_BYTES = 64 * 1024
# Samples per Opus frame (48 kHz) by TOC configuration: SILK 0-11, hybrid 12-15, CELT 16-31.
_OPUS_FRAME = (480, 960, 1920, 2880) * 3 + (480, 960) * 2 + (120, 240, 480, 960) * 4
# MP3 starts at 8 kbit/s and PCM is far above it: an MP3 or WAV length its byte count cannot hold at
# 4 kbit/s comes from a corrupt header. Opus is bounded by the samples its packets carry instead (libopus
# codes digital silence at under 2 kbit/s).
_FLOOR_BITS_PER_SECOND = {"mp3": 4000, "wav": 4000}


def seconds(data: bytes, extension: str) -> float | None:
    """The playing length of *data* saved as *extension*, in seconds to 3 decimals, or None."""
    reader = _READERS.get(extension)
    try:
        length = reader(data) if reader else None
    except (struct.error, IndexError, KeyError, ZeroDivisionError):
        length = None
    floor = _FLOOR_BITS_PER_SECOND.get(extension)
    if not length or length <= 0 or (floor and length > len(data) * 8 / floor):
        return None
    return round(length, 3)


# ── MP3 ──────────────────────────────────────────────────────────────────────


def _frame(data: bytes, at: int) -> tuple[int, int, int] | None:
    """`(bytes, samples, sample rate)` of an MPEG audio frame header at *at*, or None."""
    if at + 4 > len(data) or data[at] != 0xFF or data[at + 1] & 0xE0 != 0xE0:
        return None
    version, layer_field = (data[at + 1] >> 3) & 3, (data[at + 1] >> 1) & 3
    kbps_index, rate_index, padding = data[at + 2] >> 4, (data[at + 2] >> 2) & 3, (data[at + 2] >> 1) & 1
    if version == 1 or layer_field == 0 or kbps_index in (0, 15) or rate_index == 3:
        return None
    layer, mpeg1 = 4 - layer_field, version == 3
    bitrate = _KBPS[(mpeg1, layer)][kbps_index] * 1000
    rate = _RATES[version][rate_index]
    if layer == 1:
        return (12 * bitrate // rate + padding) * 4, 384, rate
    samples = 1152 if layer == 2 or mpeg1 else 576
    return samples // 8 * bitrate // rate + padding, samples, rate


def _starts_stream(data: bytes, at: int) -> bool:
    """Three consecutive frames at one sample rate (or fewer that end the data, or reach an ID3v1 tag): a
    lone plausible header turns up in random bytes every few hundred bytes."""
    rate = None
    for _ in range(3):
        if rate is not None and (at == len(data) or data[at:at + 3] == b"TAG"):
            return True
        frame = _frame(data, at)
        if frame is None or frame[0] <= 4 or (rate is not None and frame[2] != rate):
            return False
        rate = frame[2]
        at += frame[0]
    return at <= len(data)


def _lame_trim(frame: bytes) -> int | None:
    """For a Xing/Info frame (it carries no audio): the encoder delay plus padding its LAME extension
    records, 0 without one. None when *frame* is an audio frame."""
    at = frame.find(b"Xing")
    if at < 0:
        at = frame.find(b"Info")
    if at < 0:
        return 0 if b"VBRI" in frame else None
    flags = struct.unpack_from(">I", frame, at + 4)[0]
    # Optional fields after the flags: frame count, byte count, 100-byte TOC, quality.
    extension = at + 8 + 4 * bool(flags & 1) + 4 * bool(flags & 2) + 100 * bool(flags & 4) + 4 * bool(flags & 8)
    if extension + 24 > len(frame):
        return 0
    a, b, c = frame[extension + 21:extension + 24]
    return (a << 4 | b >> 4) + ((b & 0x0F) << 8 | c)


def _mp3(data: bytes) -> float | None:
    at = 0
    if data[:3] == b"ID3" and len(data) >= 10:
        tag = (data[6] & 0x7F) << 21 | (data[7] & 0x7F) << 14 | (data[8] & 0x7F) << 7 | (data[9] & 0x7F)
        at = 10 + tag + (10 if data[5] & 0x10 else 0)
    search_end = at + _SEARCH_BYTES
    samples = rate = trim = 0
    started = False
    while at < len(data):
        frame = _frame(data, at) if started or _starts_stream(data, at) else None
        if frame is None:
            if started:
                break
            at = data.find(b"\xff", at + 1, search_end)  # junk before the first frame
            if at < 0:
                break
            continue
        size, count, rate = frame
        if size <= 4:
            break
        header_trim = None if started else _lame_trim(data[at:at + size])
        if header_trim is None:
            samples += count
        else:
            trim = header_trim
        started = True
        at += size
    if trim < samples:
        samples -= trim
    return samples / rate if samples and rate else None


# ── WAV ──────────────────────────────────────────────────────────────────────


def _wav(data: bytes) -> float | None:
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        return None
    at, byte_rate = 12, 0
    while at + 8 <= len(data):
        chunk, size = data[at:at + 4], struct.unpack_from("<I", data, at + 4)[0]
        body = at + 8
        if chunk == b"fmt " and size >= 16 and body + 16 <= len(data):
            byte_rate = struct.unpack_from("<I", data, body + 8)[0]
        elif chunk == b"data":
            available = len(data) - body
            if size in (0, 0xFFFFFFFF) or size > available:
                size = available
            return size / byte_rate if byte_rate else None
        at = body + size + (size & 1)
    return None


# ── Ogg Opus ─────────────────────────────────────────────────────────────────


def _pages(data: bytes) -> Iterator[tuple[int, list[bytes]]]:
    """`(granule position, packets that end on this page)` for each Ogg page in order."""
    at = data.find(b"OggS")
    while at >= 0 and at + 27 <= len(data):
        granule, segments = struct.unpack_from("<q", data, at + 6)[0], data[at + 26]
        lacing = data[at + 27:at + 27 + segments]
        start = body = at + 27 + segments
        packets: list[bytes] = []
        size = 0
        for value in lacing:
            size += value
            if value < 255:
                packets.append(data[start:start + size])
                start, size = start + size, 0
        yield granule, packets
        at = data.find(b"OggS", body + sum(lacing))


def _opus_samples(packet: bytes) -> int:
    if not packet:
        return 0
    frame, code = _OPUS_FRAME[packet[0] >> 3], packet[0] & 3
    if code == 0:
        return frame
    if code in (1, 2):
        return 2 * frame
    return frame * (packet[1] & 0x3F) if len(packet) > 1 else 0


def _opus(data: bytes) -> float | None:
    """ElevenLabs' files have a start offset (the first audio page claims 312 samples more than it holds),
    which ffmpeg and browsers honour, so it is subtracted with the pre-skip."""
    head = data.find(b"OpusHead")
    if head < 0 or head + 12 > len(data):
        return None
    pre_skip = struct.unpack_from("<H", data, head + 10)[0]
    first = last = None
    carried = 0  # what the audio packets really hold: a granule claiming more is corrupt
    for index, (granule, packets) in enumerate(_pages(data)):
        if index < 2:  # identification and comment headers
            continue
        on_page = sum(_opus_samples(p) for p in packets)
        carried += on_page
        if granule < 0:  # no packet ends on this page
            continue
        if first is None:
            first = granule - on_page
        last = granule
    if first is None or last is None:
        return None
    samples = last - max(first, 0) - pre_skip
    if samples <= 0 or samples > carried:
        return None
    return samples / 48000  # Opus granules count 48 kHz samples whatever the input rate


_READERS: dict[str, Callable[[bytes], float | None]] = {"mp3": _mp3, "wav": _wav, "opus": _opus}
