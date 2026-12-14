"""The playing length the ElevenLabs sound effects and music tools report, against `main`'s readers, on a generated
corpus.

The corpus: MP3 (with and without a LAME header, other bitrates, MPEG-2 and Layer II frames), WAV (mono,
stereo, streamed sizes) and Ogg Opus (start offsets, pre-skips, silence packets), each also truncated, with
bytes flipped and with junk in front, plus random bytes; every one read as each of the three containers.
`main`'s reader (the official plugin's `audio_length.py`) runs once over the whole corpus in `main`'s
interpreter through `b.sh`; the port's runs here. Every answer must be equal, None included.
"""

import base64
import json
import os
import random
import struct
import subprocess
from pathlib import Path

import pytest
from hermes_plugin import Ref
from hermes_plugin.testing import load
from tests.differential import oneshot
from tests.integration.elevenlabs_standin import mp3, ogg_page, opus, wav

OFFICIAL = Path(os.environ.get("HERMES_OFFICIAL_PLUGINS", "/home/dev/workspaces/_refs/repos/hermes-official-plugins"))
PLUGINS = ("elevenlabs-sound-effects", "elevenlabs-music")
PORTS = Path(__file__).resolve().parents[2] / "plugins"
pytestmark = [pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine"),
              pytest.mark.skipif(not (OFFICIAL / PLUGINS[0] / "audio_length.py").is_file(),
                                 reason="no checkout of hermes-official-plugins")]

MAIN = """
import base64, importlib.util, json, sys
spec = importlib.util.spec_from_file_location("audio_length", sys.argv[1])
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
cases = json.load(sys.stdin)
print(json.dumps([module.audio_seconds(base64.b64decode(data), ext) for data, ext in cases]))
"""


def _frames(header: bytes, count: int, size: int) -> bytes:
    return (header + b"\x33" * (size - 4)) * count


def _corpus(rng: random.Random) -> list[bytes]:
    silence = b"\xf8\xff\xfe"  # a libopus digital-silence packet (CELT, 20 ms)
    head = b"OpusHead\x01\x01" + struct.pack("<HIhB", 312, 48000, 0, 0)
    quiet = (ogg_page(0, [head], 2) + ogg_page(0, [b"OpusTags" + bytes(8)])
             + ogg_page(312 + 48000 + 312, [silence] * 51, 4))
    seeds = [
        mp3(98), mp3(98, delay=0, padding=0), mp3(1), mp3(3), mp3(500, delay=1105, padding=0),
        _frames(b"\xff\xfb\x50\x00", 60, 144 * 64000 // 44100),            # MPEG-1 L3 64 kbit/s, no tag
        _frames(b"\xff\xf3\x84\x00", 60, 72 * 64000 // 24000),             # MPEG-2 L3 24 kHz
        _frames(b"\xff\xfd\x94\x00", 40, 144 * 160000 // 44100),           # MPEG-1 Layer II
        _frames(b"\xff\xfb\x90\x00", 30, 417) + b"TAG" + bytes(125),        # ID3v1 at the end
        wav(1.5), wav(2.25, rate=44100, channels=1), wav(0.01), wav(30.0, rate=8000, channels=1),
        opus(72000), opus(48000, offset=312), opus(960, pre_skip=0), opus(480000, pre_skip=3840), quiet,
    ]
    corpus = list(seeds)
    for data in seeds:
        corpus.append(data[: rng.randrange(1, len(data))])
        corpus.append(rng.randbytes(rng.randrange(1, 200)) + data)
        for _ in range(8):
            flipped = bytearray(data)
            for _ in range(rng.randrange(1, 4)):
                flipped[rng.randrange(len(flipped))] = rng.randrange(256)
            corpus.append(bytes(flipped))
    corpus.extend(rng.randbytes(rng.randrange(0, 2000)) for _ in range(150))
    corpus.extend(b"\xff" * n for n in (1, 2, 3, 4, 417, 2000))
    return corpus


@pytest.mark.parametrize("plugin", PLUGINS)
def test_every_length_matches_mains_reader(plugin: str) -> None:
    rng = random.Random(20261213)
    cases = [(data, ext) for data in _corpus(rng) for ext in ("mp3", "wav", "opus")]
    payload = json.dumps([(base64.b64encode(d).decode(), e) for d, e in cases])
    python = str(oneshot.MAIN_BIN.parent / "python")
    proc = subprocess.run([str(oneshot.BSH), python, "-I", "-c", MAIN, str(OFFICIAL / plugin / "audio_length.py")],
                          input=payload,
                          capture_output=True, text=True, timeout=300, check=True)
    theirs = json.loads(proc.stdout)
    seconds = load(PORTS / plugin).function(Ref("audio_length", "seconds"))
    ours = [seconds(data, ext) for data, ext in cases]
    mismatched = [(i, cases[i][1], theirs[i], ours[i]) for i in range(len(cases)) if theirs[i] != ours[i]]
    assert not mismatched, mismatched[:10]
    readable = [t for t in theirs if t is not None]
    assert len(readable) > 40, "the corpus must reach the readers, not only their refusals"
