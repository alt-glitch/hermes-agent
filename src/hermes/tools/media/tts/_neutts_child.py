"""NeuTTS synthesis in a child interpreter, so the ~500 MB model is gone when it exits.

Run as a script by `_local.speak_neutts`; imports nothing from Hermes. Progress and errors go to
stderr, success as an `OK: <path>` line.
"""
from __future__ import annotations

import argparse
import importlib
import struct
import sys
from pathlib import Path
from typing import Any


def _write_wav(path: Path, samples: Any, rate: int = 24000) -> None:
    """Float samples as 16-bit mono PCM WAV (when soundfile is absent)."""
    np = importlib.import_module("numpy")

    pcm = (np.clip(np.asarray(samples, dtype=np.float32).flatten(), -1.0, 1.0) * 32767).astype(np.int16)
    size = len(pcm) * 2
    with open(path, "wb") as handle:
        handle.write(b"RIFF" + struct.pack("<I", 36 + size) + b"WAVEfmt ")
        handle.write(struct.pack("<IHHIIHH", 16, 1, 1, rate, rate * 2, 2, 16))
        handle.write(b"data" + struct.pack("<I", size) + pcm.tobytes())


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="NeuTTS synthesis helper")
    for flag in ("--text", "--out", "--ref-audio", "--ref-text"):
        parser.add_argument(flag, required=True)
    parser.add_argument("--model", default="neuphonic/neutts-air-q4-gguf")
    parser.add_argument("--device", default="cpu")
    args = parser.parse_args(argv)
    ref_audio, ref_text = Path(args.ref_audio).expanduser(), Path(args.ref_text).expanduser()
    for label, path in (("reference audio", ref_audio), ("reference text", ref_text)):
        if not path.exists():
            print(f"Error: {label} not found: {path}", file=sys.stderr)
            return 1
    try:
        neutts = importlib.import_module("neutts")
    except ImportError:
        print("Error: neutts not installed. Run hermes setup tts and choose NeuTTS.", file=sys.stderr)
        return 1
    # llama_cpp offloads only for the literal "gpu", torch accepts only "cuda": one flag, two spellings.
    engine = neutts.NeuTTS(backbone_repo=args.model, backbone_device="gpu" if args.device == "cuda" else args.device,
                           codec_repo="neuphonic/neucodec", codec_device=args.device)
    audio = engine.infer(args.text, engine.encode_reference(str(ref_audio)),
                         ref_text.read_text(encoding="utf-8-sig").strip())
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        soundfile = importlib.import_module("soundfile")
    except ImportError:
        _write_wav(out, audio)
    else:
        soundfile.write(str(out), audio, 24000)
    print(f"OK: {out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
