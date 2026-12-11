"""Engines on this machine: Edge (the edge-tts websocket client), Piper, KittenTTS, NeuTTS, and the
user's command providers.

The engine packages come through the provisioner and are imported inside the call that uses them.
NeuTTS runs in a child interpreter so its ~500 MB model leaves memory with it.
"""

import asyncio
import importlib
import shutil
import sys
import tempfile
import wave
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from hermes.core import units
from hermes.tools.exec import child_environ
from hermes.tools.exec.spawn import run
from hermes.tools.media.tts import command_providers
from hermes.tools.media.tts.audio import finish_wav, wav_sidecar
from hermes.tools.media.tts.vendors import Call

COMMAND_FORMATS = frozenset({"mp3", "wav", "ogg", "flac", "m4a", "aac", "amr", "opus"})
_SAMPLES = Path(__file__).with_name("neutts_samples")
_PIPER_KNOBS = ("length_scale", "noise_scale", "noise_w_scale", "volume", "normalize_audio", "speaker_id")


def speak_edge(call: Call, text: str, out: str) -> str:
    edge_tts = importlib.import_module("edge_tts")

    own = call.own("edge")
    speed = float(own.get("speed", call.tts.get("speed", 1.0)))
    voice = str(own.get("voice", "en-US-AriaNeural"))
    rate = f"{round((speed - 1.0) * 100):+d}%"   # 1.0 gives "+0%", edge-tts's own default

    def speak() -> None:
        asyncio.run(edge_tts.Communicate(text, voice, rate=rate).save(out))
    with ThreadPoolExecutor(max_workers=1) as pool:   # a worker owns its event loop whatever the caller runs
        pool.submit(speak).result(timeout=60)
    return out


def _piper_voice(call: Call, name: str, voices: Path) -> str:
    """*name* as an .onnx file: a path, a cached download, or downloaded now into *voices*."""
    given = Path(name).expanduser()
    if given.suffix.lower() == ".onnx" and given.exists():
        return str(given)
    cached = voices / f"{name}.onnx"
    if cached.exists() and (voices / f"{name}.onnx.json").exists():
        return str(cached)
    done = run([sys.executable, "-m", "piper.download_voices", name, "--download-dir", str(voices)], cwd=str(voices),
               env=child_environ(call.environ), timeout=units.seconds(300), stop=lambda: call.cancel.is_set,
               merge=False)
    if done.timed_out:
        raise RuntimeError(f"Piper voice download timed out after 300s for '{name}'")
    if done.returncode != 0:
        detail = done.stderr.decode("utf-8", "replace").strip() or "no stderr output"
        raise RuntimeError(f"Piper voice download failed for '{name}': {detail[:400]}")
    if not cached.exists():
        raise RuntimeError(f"Piper voice download completed but {cached} is missing — check voice name (see: "
                           "https://github.com/OHF-Voice/piper1-gpl/blob/main/docs/VOICES.md)")
    return str(cached)


def speak_piper(call: Call, text: str, out: str) -> str:
    piper = importlib.import_module("piper")

    own = call.own("piper")
    voices = Path(own.get("voices_dir") or call.home / "cache" / "piper-voices").expanduser()
    voices.mkdir(parents=True, exist_ok=True)
    model = _piper_voice(call, str(own.get("voice") or "en_US-lessac-medium"), voices)
    voice = piper.PiperVoice.load(model, use_cuda=bool(own.get("use_cuda", False)))
    options: dict[str, Any] = {}
    knobs = getattr(piper, "SynthesisConfig", None)   # newer piper-tts only; asked for only when configured
    if knobs is not None and any(knob in own for knob in _PIPER_KNOBS):
        speaker = own.get("speaker_id", 0)
        options["syn_config"] = knobs(
            length_scale=float(own.get("length_scale", 1.0)), noise_scale=float(own.get("noise_scale", 0.667)),
            noise_w_scale=float(own.get("noise_w_scale", 0.8)), volume=float(own.get("volume", 1.0)),
            normalize_audio=bool(own.get("normalize_audio", True)), speaker_id=speaker if type(speaker) is int else 0)
    wav = wav_sidecar(out)
    with wave.open(wav, "wb") as handle:
        voice.synthesize_wav(text, handle, **options)
    return finish_wav(wav, out, call.ffmpeg)


def speak_kittentts(call: Call, text: str, out: str) -> str:
    soundfile = importlib.import_module("soundfile")
    kittentts = importlib.import_module("kittentts")

    own = call.own("kittentts")
    model = kittentts.KittenTTS(own.get("model", "KittenML/kitten-tts-nano-0.8-int8"))
    audio = model.generate(text, voice=own.get("voice", "Jasper"), speed=own.get("speed", 1.0),
                           clean_text=own.get("clean_text", True))
    wav = wav_sidecar(out)
    soundfile.write(wav, audio, 24000)
    return finish_wav(wav, out, call.ffmpeg)


def speak_neutts(call: Call, text: str, out: str) -> str:
    own = call.own("neutts")
    wav = wav_sidecar(out)
    argv = [sys.executable, str(Path(__file__).with_name("neutts_child.py")), "--text", text, "--out", wav,
            "--ref-audio", own.get("ref_audio", "") or str(_SAMPLES / "jo.wav"),
            "--ref-text", own.get("ref_text", "") or str(_SAMPLES / "jo.txt"),
            "--model", own.get("model", "neuphonic/neutts-air-q4-gguf"), "--device", own.get("device", "cpu")]
    done = run(argv, cwd=tempfile.gettempdir(), env=child_environ(call.environ), timeout=units.seconds(120),
               stop=lambda: call.cancel.is_set, merge=False)
    if done.returncode != 0:
        lines = [line for line in done.stderr.decode("utf-8", "replace").strip().splitlines()
                 if not line.startswith("OK:")]
        raise RuntimeError(f"NeuTTS synthesis failed: {chr(10).join(lines) or 'unknown error'}")
    return finish_wav(wav, out, call.ffmpeg)


def command_format(entry: Mapping[str, Any], path: str | None = None) -> str:
    """The output format: the path's own suffix when it names one, else `format` / `output_format`."""
    suffix = Path(path).suffix.lower().lstrip(".") if path else ""
    return suffix if suffix in COMMAND_FORMATS else command_providers.output_format(entry, COMMAND_FORMATS, "mp3")


def speak_command(call: Call, text: str, out: str, name: str, entry: Mapping[str, Any]) -> str:
    """Run `tts.providers.<name>.command`. It writes to a file Hermes names inside a private directory;
    the audio is moved to *out* afterwards, so a model-chosen path never reaches the shell."""
    template = str(entry.get("command") or "").strip()
    if not template:
        raise ValueError(f"tts.providers.{name}.command is not configured")
    output = Path(out).expanduser()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.unlink(missing_ok=True)
    idle = command_providers.timeout(entry, 120)
    fmt = command_format(entry, str(output))
    with tempfile.TemporaryDirectory() as scratch:
        script = Path(scratch) / "input.txt"
        script.write_text(text, encoding="utf-8")
        staged = Path(scratch) / f"output.{fmt}"
        command = command_providers.render(template, {
            "input_path": str(script), "text_path": str(script), "output_path": str(staged), "format": fmt,
            "voice": str(entry.get("voice", "")), "model": str(entry.get("model", "")),
            "speed": str(entry.get("speed", call.tts.get("speed", "")))})
        try:
            command_providers.run_command(command, entry, call.environ, idle, call.cancel)
        except command_providers.CommandFailed as failed:
            if failed.code is None:
                raise RuntimeError(f"TTS provider '{name}' timed out after {idle:g}s") from failed
            raise RuntimeError(f"TTS provider '{name}' exited with code {failed.code}: {failed.detail()}") from failed
        if staged.is_file():
            shutil.move(str(staged), str(output))
    if not output.exists() or output.stat().st_size <= 0:
        raise RuntimeError(f"TTS provider '{name}' produced no output at {output}")
    return str(output)


def local_missing(name: str) -> str:
    """The refusal when a local engine's package is not installed."""
    return {
        "neutts": "NeuTTS provider selected but neutts is not installed. Run hermes setup tts and choose NeuTTS; "
                  "espeak-ng is also required.",
        "kittentts": "KittenTTS provider selected but 'kittentts' package not installed. Run 'hermes setup tts' "
                     "and choose KittenTTS.",
        "piper": "Piper provider selected but 'piper-tts' package not installed. Run 'hermes tools' and select "
                 "Piper under TTS.",
    }[name]
