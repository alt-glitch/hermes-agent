"""How the ElevenLabs Music port splits `/v1/music/detailed`'s multipart/mixed answer, against `main`'s splitter, on a
generated corpus.

`main` split the answer by hand (elevenlabs_api.py `split_multipart`); the port uses the standard library's MIME
parser. The corpus is replies whose audio holds what a hand-written splitter or a mail parser could get wrong: CR, LF
and CRLF runs (also at the very end), blank-line pairs, dashes, boundary-like lines, NUL and high bytes; quoted and
bare boundaries, an attachment part without an audio type, and replies with no audio part. `main`'s function runs once
over the whole corpus in `main`'s interpreter through `b.sh`; the port's runs here. Every answer (metadata and audio
bytes, or a refusal) must be equal.
"""

import base64
import json
import os
import random
import subprocess
from pathlib import Path

import pytest
from hermes_plugin import Ref
from hermes_plugin.testing import load
from tests.differential import oneshot

OFFICIAL = Path(os.environ.get("HERMES_OFFICIAL_PLUGINS", "/home/dev/workspaces/_refs/repos/hermes-official-plugins"))
API = OFFICIAL / "elevenlabs-music" / "elevenlabs_api.py"
PORT = Path(__file__).resolve().parents[2] / "plugins" / "elevenlabs-music"
pytestmark = [pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine"),
              pytest.mark.skipif(not API.is_file(), reason="no checkout of hermes-official-plugins")]

MAIN = """
import base64, importlib.util, json, sys
spec = importlib.util.spec_from_file_location("elevenlabs_api", sys.argv[1])
module = sys.modules["elevenlabs_api"] = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
out = []
for ctype, body in json.load(sys.stdin):
    response = module.Response(200, base64.b64decode(body), "OK", {"content-type": ctype})
    try:
        metadata, audio, _kind = module.split_multipart(response)
        out.append([metadata, base64.b64encode(audio).decode()])
    except module.ToolFailure:
        out.append(None)
print(json.dumps(out))
"""
SPECIALS = (b"\r", b"\n", b"\r\n", b"\r\n\r\n", b"--", b"\xff\xfb", b"\x00", b"\r\n--b", b"--xyz\r\n", b"\n\n")


def _case(rng: random.Random, index: int) -> tuple[str, bytes]:
    boundary = rng.choice(["xyz", "----abc123", f"b0undary_{index}"])
    audio = bytearray(rng.randbytes(rng.randint(0, 3000)))
    for _ in range(rng.randint(0, 6)):
        at = rng.randint(0, len(audio))
        audio[at:at] = rng.choice(SPECIALS)
    if rng.random() < 0.3:
        audio += rng.choice(SPECIALS)
    data = bytes(audio).replace(b"--" + boundary.encode(), b"-x")
    meta = json.dumps({"song_metadata": {"title": "té" * rng.randint(0, 3)}, "n": index}).encode()
    kind = rng.choice(["audio/mpeg", "audio/mpeg; charset=binary", "application/octet-stream"])
    disposition = rng.choice(["", 'Content-Disposition: attachment; filename="a.mp3"\r\n'])
    body = (f"--{boundary}\r\nContent-Type: application/json\r\n\r\n".encode() + meta
            + f"\r\n--{boundary}\r\nContent-Type: {kind}\r\n{disposition}\r\n".encode() + data
            + f"\r\n--{boundary}--\r\n".encode())
    quoted = f'"{boundary}"' if rng.random() < 0.5 else boundary
    return f"multipart/mixed; boundary={quoted}", body


def test_every_reply_splits_as_mains_splitter_split_it() -> None:
    rng = random.Random(20261213)
    cases = [_case(rng, i) for i in range(1500)]
    cases += [("multipart/mixed; boundary=zz", b"--zz\r\nContent-Type: application/json\r\n\r\n{}\r\n--zz--\r\n"),
              ("application/json", b"{}"), ("multipart/mixed", b"")]
    payload = json.dumps([(ctype, base64.b64encode(body).decode()) for ctype, body in cases])
    python = str(oneshot.MAIN_BIN.parent / "python")
    proc = subprocess.run([str(oneshot.BSH), python, "-c", MAIN, str(API)], input=payload, capture_output=True,
                          text=True, timeout=300, check=True)
    theirs = json.loads(proc.stdout)
    plugin = load(PORT)
    split = plugin.function(Ref("elevenlabs_api", "split_multipart"))
    response = plugin.function(Ref("elevenlabs_api", "Response"))
    failure = plugin.function(Ref("jobs", "Failure"))
    ours = []
    for ctype, body in cases:
        try:
            metadata, audio = split(response(200, body, "OK", {"content-type": ctype}))
            ours.append([metadata, base64.b64encode(audio).decode()])
        except failure:
            ours.append(None)
    mismatched = [i for i in range(len(cases)) if theirs[i] != ours[i]]
    assert not mismatched, [(i, theirs[i], ours[i]) for i in mismatched[:3]]
    # A part typed application/octet-stream without an attachment disposition is not audio to either side.
    assert sum(t is not None for t in theirs) > 1000, "the corpus must reach the splitter, not only its refusal"
