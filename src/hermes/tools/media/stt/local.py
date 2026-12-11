"""Transcription on this machine: faster-whisper, the local whisper command (`HERMES_LOCAL_STT_COMMAND` or a
`whisper` CLI), and the user's `stt.providers.<name>` command providers.

faster-whisper comes through the provisioner and is imported inside the call. A loaded model is kept in
the `models` dict the caller passes (a gateway keeps one per process and clears it to unload); without one
the model is loaded for the call.
"""

import importlib
import platform
import shlex
import tempfile
from collections.abc import Mapping, MutableMapping
from pathlib import Path
from typing import Any

from hermes.core import units
from hermes.core.scalars import parse_bool, parse_float, parse_int
from hermes.tools.exec import child_environ
from hermes.tools.exec.spawn import run
from hermes.tools.media.stt.audio import to_wav, transcode
from hermes.tools.media.stt.cloud import Job
from hermes.tools.media.stt.settings import LOCAL_COMMAND_ENV, Transcript, local_command
from hermes.tools.media.tts import CommandFailed, render, run_command

_ALIASES = {"繁體中文": "zh", "繁体中文": "zh", "简体中文": "zh",
            "簡體中文": "zh"}
_CUDA_MARKERS = ("libcublas", "libcudnn", "libcudart", "cannot be loaded", "cannot open shared object",
                 "no kernel image is available", "CUBLAS_STATUS_NOT_SUPPORTED", "no CUDA-capable device",
                 "CUDA driver version is insufficient")
COMMAND_FORMATS = ("txt", "json", "srt", "vtt")


def language_code(raw: str | None, supported: Any = None) -> str | None:
    """A Whisper language code for *raw* (`en-US` is `en`), or None so the caller falls back."""
    if not isinstance(raw, str) or not raw.strip():
        return None
    candidate = _ALIASES.get(raw.strip(), raw.strip().casefold().replace("_", "-").split("-", 1)[0])
    if not (candidate.isascii() and candidate.isalpha() and (len(candidate) == 2 or candidate in ("haw", "yue"))):
        return None
    if isinstance(supported, (list, tuple, set, frozenset)) and candidate not in {str(c).casefold() for c in supported}:
        return None
    return candidate


def _cuda_trouble(error: BaseException) -> bool:
    """A missing or broken CUDA runtime (not "out of memory", which the user should see)."""
    return any(marker in str(error) for marker in _CUDA_MARKERS)


def _load(model: str, device: str, compute: str) -> Any:
    """A cached model without touching the Hub; downloaded only on a cache miss."""
    whisper = importlib.import_module("faster_whisper")
    try:
        return whisper.WhisperModel(model, device=device, compute_type=compute, local_files_only=True)
    except (OSError, RuntimeError) as error:
        # An interrupted first download leaves a snapshot without weights: "Unable to open file".
        if isinstance(error, RuntimeError) and "Unable to open file" not in str(error):
            raise
    try:
        return whisper.WhisperModel(model, device=device, compute_type=compute, local_files_only=False)
    except OSError as error:
        raise RuntimeError(f"Unable to download faster-whisper model '{model}': {error}. If huggingface.co is "
                           "unreachable, set HF_ENDPOINT to an accessible mirror; when using a mirror with hf-xet "
                           "installed, also set HF_HUB_DISABLE_XET=1.") from error


def _model(name: str, own: Mapping[str, Any], models: MutableMapping[str, Any] | None, cpu: bool = False) -> Any:
    device, compute = ("cpu", "int8") if cpu else (str(own.get("device", "auto")), str(own.get("compute_type", "auto")))
    if platform.system() == "Darwin" and platform.machine().lower() in ("arm64", "aarch64"):
        device, compute = "cpu", "int8"   # ctranslate2's device autodetection can abort in native code there
    cache_key = f"{name}|{device}|{compute}"
    if models is not None and cache_key in models:
        return models[cache_key]
    try:
        loaded = _load(name, device, compute)
    except Exception as error:
        if cpu or not _cuda_trouble(error):
            raise
        return _model(name, own, models, cpu=True)
    if models is not None:
        models.clear()   # one model at a time: each is hundreds of MB
        models[cache_key] = loaded
    return loaded


def _options(job: Job, own: Mapping[str, Any], supported: Any) -> dict[str, Any]:
    """Silence never reaches the model (VAD), one hallucination cannot seed the next, and the confidence gate
    runs inside faster-whisper with the configured thresholds."""
    vad = own.get("vad", True)
    options: dict[str, Any] = {"beam_size": 5, "condition_on_previous_text": False,
                               "vad_filter": vad is None or bool(vad)}
    if options["vad_filter"]:
        options["vad_parameters"] = {"min_silence_duration_ms": parse_int(own.get("vad_min_silence_ms"), 500)}
    options["no_speech_threshold"] = parse_float(own.get("no_speech_prob_threshold"), 0.6)
    options["log_prob_threshold"] = parse_float(own.get("logprob_threshold"), -1.0)
    if language := language_code(job.settings.language("local"), supported):
        options["language"] = language
    prompt = job.prompt or own.get("initial_prompt")
    if isinstance(prompt, str) and prompt.strip():
        options["initial_prompt"] = prompt
    return options


def faster_whisper(job: Job, models: MutableMapping[str, Any] | None = None) -> Transcript:
    packages = job.settings.packages
    if not packages.available("stt-whisper"):
        try:
            packages.ensure("stt-whisper")
        except Exception:
            return Transcript.failed("faster-whisper not installed")
    own = job.settings.own("local")
    try:
        model = _model(job.model, own, models)
        options = _options(job, own, getattr(model, "supported_languages", None))
        try:
            segments, _info = model.transcribe(job.path, **options)
            segments = list(segments)   # decoding (and a lazy CUDA load) happens while iterating
        except Exception as error:
            if not _cuda_trouble(error):
                raise
            model = _model(job.model, own, models, cpu=True)
            segments = list(model.transcribe(job.path, **options)[0])
        return Transcript.ok(_confident(segments, options), "local")
    except Exception as error:
        return Transcript.failed(f"Local transcription failed: {error}")


def _confident(segments: list[Any], options: Mapping[str, Any]) -> str:
    """Segment texts, without the ones that are both probably silence and decoded with low confidence."""
    kept = []
    for segment in segments:
        try:
            dropped = (float(segment.no_speech_prob) > options["no_speech_threshold"]
                       and float(segment.avg_logprob) < options["log_prob_threshold"])
        except (AttributeError, TypeError, ValueError):
            dropped = False
        if not dropped:
            kept.append(segment.text.strip())
    return " ".join(kept).strip()


def whisper_command(job: Job) -> Transcript:
    """Run the local whisper command template and read back the `.txt` it writes."""
    template = local_command(job.settings)
    if not template:
        return Transcript.failed(f"{LOCAL_COMMAND_ENV} not configured and no local whisper binary was found")
    language = language_code(job.settings.language("local")) or "en"
    try:
        with tempfile.TemporaryDirectory(prefix="hermes-local-stt-") as work:
            wav, problem = to_wav(job.path, work, job.ffmpeg)
            if problem or wav is None:
                return Transcript.failed(problem or "conversion failed")
            command = template.format(input_path=shlex.quote(wav), output_dir=shlex.quote(work),
                                      language=shlex.quote(language), model=shlex.quote(job.model))
            done = run(shlex.split(command), cwd=work, env=child_environ(job.settings.environ),
                       timeout=units.seconds(300),
                       stop=lambda: job.cancel.is_set, merge=False)
            if done.returncode != 0:
                detail = (done.stderr.decode("utf-8", "replace").strip() or done.output.decode("utf-8", "replace")
                          .strip() or f"exit status {done.returncode}")
                return Transcript.failed(f"Local STT failed: {detail}")
            found = sorted(Path(work).glob("*.txt"))
            if not found:
                return Transcript.failed("Local STT command completed but did not produce a .txt transcript")
            return Transcript.ok(found[0].read_text(encoding="utf-8-sig").strip(), "local_command")
    except KeyError as error:
        return Transcript.failed(f"Invalid {LOCAL_COMMAND_ENV} template, missing placeholder: {error}")
    except Exception as error:
        return Transcript.failed(f"Local transcription failed: {error}")


def command_provider(job: Job, name: str, entry: Mapping[str, Any], model: str | None) -> Transcript:
    """`stt.providers.<name>`: placeholders `{input_path}` (the file, or a 16 kHz mono m4a with
    `normalize: true`), `{output_path}`, `{output_dir}`, `{format}`, `{language}` (default `en`), `{model}`.
    The transcript is the output file, else stdout."""
    from hermes.tools.media.tts.command_providers import output_format, timeout

    template = str(entry.get("command") or "").strip()
    if not template:
        return Transcript.failed(f"stt.providers.{name}.command is not configured", name)
    audio = Path(job.path).expanduser()
    if not audio.exists():
        return Transcript.failed(f"Audio file not found: {job.path}", name)
    idle, fmt = timeout(entry, 300), output_format(entry, COMMAND_FORMATS, "txt")
    language = entry.get("language") or job.settings.language(name) or "en"
    try:
        with tempfile.TemporaryDirectory(prefix=f"hermes-cmd-stt-{name}-") as work:
            source = str(audio.resolve())
            if parse_bool(entry.get("normalize"), False):
                converted, problem = transcode(source, work, job.ffmpeg)
                if problem or converted is None:
                    why = problem or "unknown ffmpeg failure"
                    return Transcript.failed(f"stt.providers.{name}.normalize: true but the audio could not be "
                                             f"normalized for the command provider: {why}", name)
                source = converted
            out = Path(work) / f"transcript.{fmt}"
            command = render(template, {"input_path": source, "output_path": str(out), "output_dir": work,
                                        "format": fmt, "language": str(language),
                                        "model": str(model or entry.get("model") or "")})
            ran = run_command(command, entry, job.settings.environ, idle, job.cancel)
            text = out.read_text(encoding="utf-8-sig", errors="replace").strip() if out.exists() else ""
    except CommandFailed as failed:
        if failed.code is None:
            return Transcript.failed(f"STT command provider '{name}' timed out after {idle:g}s", name)
        return Transcript.failed(f"STT command provider '{name}' exited with code {failed.code}: {failed.detail()}",
                                 name)
    except OSError as error:
        return Transcript.failed(f"STT command provider '{name}' failed: {error}", name)
    if not (text or ran.stdout.strip()):
        return Transcript.failed(f"Command STT provider wrote no output file at {out} and produced no stdout", name)
    return Transcript.ok(text or ran.stdout.strip(), name)
