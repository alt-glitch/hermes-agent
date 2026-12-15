"""Audio before transcription: validation, the one 16 kHz mono m4a encode, WeChat `.silk` and Apple `.caf`
inputs, the cloud pre-upload silence trim, and recordings over a vendor's upload limit.

ffmpeg and ffprobe run through the tools' spawn primitive with the allowlisted environment (TS12). Every
trim or split step is best-effort: on any failure the original file is uploaded.
"""

import contextlib
import os
import re
import shutil
import tempfile
from collections.abc import Callable
from difflib import SequenceMatcher
from pathlib import Path

from hermes.core.scalars import parse_bool, parse_int
from hermes.model import Cancel
from hermes.tools.media.stt.settings import Settings, Transcript
from hermes.tools.media.tts import Tool, find_tool
from pm import InstallError

SUPPORTED = frozenset({".mp3", ".mp4", ".mpeg", ".mpga", ".m4a", ".wav", ".webm", ".ogg", ".oga", ".opus", ".aac",
                       ".flac", ".caf"})
MAX_UPLOAD = 25 * 1024 * 1024
_MB = 1024 * 1024
_M4A = ("-vn", "-ac", "1", "-ar", "16000", "-c:a", "aac", "-b:a", "32k", "-movflags", "+faststart")
_HALLUCINATIONS = frozenset({
    "thank you", "thanks for watching", "subscribe to my channel", "like and subscribe", "please subscribe",
    "thank you for watching", "bye", "you", "the end", "продолжение следует", "sous-titres",
    "sous-titres réalisés par la communauté d'amara.org",
    "sottotitoli creati dalla comunità amara.org", "untertitel von stephanie geiges", "amara.org",
    "www.mooji.org", "ご視聴ありがとうございました"})
_REPEATED = re.compile(r"^(?:thank you|thanks|bye|you|ok|okay|the end|\.|\s|,|!)+$", re.IGNORECASE)


def hallucination(text: str) -> bool:
    """A phrase Whisper invents on silence."""
    cleaned = text.strip().lower()
    return not cleaned or cleaned.rstrip(".!") in _HALLUCINATIONS or bool(_REPEATED.match(cleaned))


def stop_phrase(text: str, phrases: object) -> bool:
    """Is *text* exactly one of `voice.stop_phrases` (`main`'s `is_voice_stop_phrase`)? The whole utterance,
    lowercased and with surrounding punctuation stripped, must equal a phrase, so "stop doing that and try again"
    still reaches the agent. One string is one phrase, an empty list turns the check off, anything else malformed
    is the default `stop`."""
    if isinstance(phrases, str):
        phrases = [phrases]
    if not isinstance(phrases, (list, tuple)):
        phrases = ("stop",)
    wanted = {str(p).strip().lower() for p in phrases if isinstance(p, (str, int, float)) and str(p).strip()}
    cleaned = text.strip().lower().strip(".,!?;: \t\n\"'")
    return bool(cleaned) and cleaned in wanted


def is_reply_echo(text: str, reply: str) -> bool:
    """Was a take made near playback just the reply coming back over the mic?
    Short answers survive even if the agent just said the same word. A partial recording
    can match a window of the reply despite its low similarity to the whole."""
    heard = " ".join(text.lower().split())
    if len(heard) < 10:
        return False
    spoken = " ".join(reply.lower().split())
    if not spoken or heard in spoken:
        return bool(spoken)
    matcher = SequenceMatcher(None, heard, spoken)
    if matcher.ratio() >= 0.6:
        return True
    if len(heard) >= len(spoken):
        return False
    # Align a possible fragment on each common block instead of comparing every offset
    # of a long response with the whole utterance.
    starts = {max(0, min(b - a, len(spoken) - len(heard))) for a, b, size in matcher.get_matching_blocks() if size}
    return any(SequenceMatcher(None, heard, spoken[i:i + len(heard)]).ratio() >= 0.6 for i in starts)


def check_source(path: str, *, cap: bool) -> Transcript | None:
    """Refuse a link, a missing path, a directory, or (with *cap*) a file over the 25 MB upload limit."""
    audio = Path(path)
    if os.path.islink(audio):
        return Transcript.failed(f"Path is a symbolic link: {path}")
    if not audio.exists():
        return Transcript.failed(f"Audio file not found: {path}")
    if not audio.is_file():
        return Transcript.failed(f"Path is not a file: {path}")
    try:
        size = audio.stat().st_size
    except OSError as error:
        return Transcript.failed(f"Failed to access file: {error}")
    if cap and size > MAX_UPLOAD:
        return Transcript.failed(f"File too large: {size / _MB:.1f}MB (max {MAX_UPLOAD / _MB:.0f}MB)")
    return None


def check_audio(path: str) -> Transcript | None:
    """`check_source`, then the extension must be one a transcriber reads."""
    if refused := check_source(path, cap=False):
        return refused
    suffix = Path(path).suffix
    if suffix.lower() in SUPPORTED:
        return None
    return Transcript.failed(f"Unsupported format: {suffix}. Supported: {', '.join(sorted(SUPPORTED))}")


def _detail(stderr: bytes, stdout: bytes = b"") -> str:
    return next((t for t in (stderr.decode("utf-8", "replace").strip(), stdout.decode("utf-8", "replace").strip())
                 if t), "command failed")


def encode_m4a(ffmpeg: Tool, source: str, out: str, audio_filter: str | None = None) -> None:
    """The one STT encode (16 kHz mono 32 kbps AAC); raises RuntimeError with ffmpeg's message."""
    done = ffmpeg.run(["-y", "-i", source, *(("-af", audio_filter) if audio_filter else ()), *_M4A, out],
                      timeout=120)
    if done.returncode != 0:
        raise RuntimeError(_detail(done.stderr, done.output))


def transcode(source: str, work: str, ffmpeg: Tool | None) -> tuple[str | None, str | None]:
    """A compact m4a of *source* in *work*: `(path, None)` or `(None, error)`."""
    if ffmpeg is None:
        return None, "audio needs transcoding for the STT API, but ffmpeg was not found"
    out = os.path.join(work, f"{Path(source).stem or 'audio'}-stt.m4a")
    try:
        encode_m4a(ffmpeg, source, out)
    except (RuntimeError, OSError) as error:
        return None, f"failed to transcode audio for the STT API: {error}"
    return out, None


def silk_to_wav(path: str, settings: Settings) -> tuple[str | None, str | None, Transcript | None]:
    """A WeChat `.silk` voice note as a temporary WAV: `(wav, its directory, None)` or the refusal."""
    if Path(path).suffix.lower() != ".silk":
        return path, None, None
    if not settings.packages.available("silk"):
        with contextlib.suppress(InstallError):
            settings.packages.ensure("silk")
        if not settings.packages.available("silk"):
            return None, None, Transcript.failed("Unsupported format: .silk. Install the optional 'pilk' dependency "
                                                 "to enable WeChat voice transcription.")
    work = tempfile.mkdtemp(prefix="hermes-silk-")
    out = os.path.join(work, f"{Path(path).stem}.wav")
    try:
        import importlib

        importlib.import_module("pilk").silk_to_wav(path, out)
        if not Path(out).is_file() or Path(out).stat().st_size == 0:
            raise RuntimeError("pilk did not produce a readable WAV file")
    except Exception as error:
        shutil.rmtree(work, ignore_errors=True)
        return None, None, Transcript.failed(f"Failed to convert .silk audio for transcription: {error}")
    return out, work, None


def caf_to_wav(path: str, work: str, ffmpeg: Tool | None, cancel: Cancel, environ: dict[str, str]) -> str | None:
    """Apple CAF as WAV via ffmpeg, else `afconvert`; None when neither manages it."""
    out = os.path.join(work, f"{Path(path).stem}.wav")
    attempts: list[tuple[Tool, list[str]]] = []
    if ffmpeg is not None:
        attempts.append((ffmpeg, ["-y", "-i", path, out]))
    if (afconvert := find_tool("afconvert", environ, cancel)) is not None:
        attempts.append((afconvert, [path, out, "-d", "LEI16", "-f", "WAVE"]))
    for tool, args in attempts:
        if tool.run(args, timeout=300).returncode == 0:
            return out
    return None


def to_wav(path: str, work: str, ffmpeg: Tool | None) -> tuple[str | None, str | None]:
    """WAV for a local whisper CLI (WAV and AIFF pass as they are)."""
    if Path(path).suffix.lower() in (".wav", ".aiff", ".aif"):
        return path, None
    if ffmpeg is None:
        return None, "Local STT fallback requires ffmpeg for non-WAV inputs, but ffmpeg was not found"
    out = os.path.join(work, f"{Path(path).stem}.wav")
    done = ffmpeg.run(["-y", "-i", path, out], timeout=300)
    if done.timed_out:
        return None, "Audio conversion for local STT timed out"
    if done.returncode != 0:
        return None, f"Failed to convert audio for local STT: {_detail(done.stderr, done.output)}"
    return out, None


def duration(path: str, ffprobe: Tool | None) -> float | None:
    if ffprobe is None:
        return None
    done = ffprobe.run(["-v", "error", "-show_entries", "format=duration", "-of",
                        "default=noprint_wrappers=1:nokey=1", path])
    try:
        return float(done.output.decode().strip()) if done.returncode == 0 else None
    except ValueError:
        return None


def trim_silence(path: str, settings: Settings, ffmpeg: Tool | None, ffprobe: Tool | None) -> str | None:
    """A copy of *path* with long pauses collapsed (`stt.cloud_trim_*`), or None to upload the original:
    trim off, no ffmpeg, under 12 s, a near-empty result, or under 10% saved. The caller removes the
    returned file's directory."""
    if not parse_bool(settings.stt.get("cloud_trim_silence", True), True) or ffmpeg is None:
        return None
    threshold = parse_int(settings.stt.get("cloud_trim_threshold_db"), -40)
    keep = max(parse_int(settings.stt.get("cloud_trim_keep_ms"), 300), 0) / 1000.0
    original = duration(path, ffprobe)
    if not original or original < 12.0:
        return None
    work = tempfile.mkdtemp(prefix="hermes-stt-trim-")
    out = os.path.join(work, f"{Path(path).stem or 'audio'}-trimmed.m4a")
    expression = (f"silenceremove=start_periods=1:start_threshold={threshold}dB:start_silence={keep}:"
                  f"stop_periods=-1:stop_threshold={threshold}dB:stop_silence={keep}")
    try:
        encode_m4a(ffmpeg, path, out, expression)
        trimmed = duration(out, ffprobe)
        if trimmed and trimmed >= max(0.3, 2 * keep) and trimmed <= original * 0.9:
            return out
    except (RuntimeError, OSError):
        pass
    shutil.rmtree(work, ignore_errors=True)
    return None


# Vendor per-request caps; unlisted providers get the OpenAI-shaped 25 MB.
_MAX_BYTES = {"openai": 25 * _MB, "groq": 25 * _MB, "mistral": 500 * _MB, "xai": 500 * _MB,
              "elevenlabs": 5 * 1024 * _MB - 1}
# Measured: the gpt-4o transcribers cut off near 2,000 output tokens; whisper-1 needs ~3% of real time.
_OPENAI_MAX_SECONDS = {"gpt-4o-transcribe": 450.0, "gpt-4o-mini-transcribe": 450.0, "whisper-1": 600.0}


def upload_limit(provider: str, model: str | None) -> tuple[int, float | None]:
    seconds = _OPENAI_MAX_SECONDS.get(model or "") if provider == "openai" else (
        3600.0 if provider == "mistral" else None)
    return _MAX_BYTES.get(provider, MAX_UPLOAD), seconds


def _fits(path: str, limit: tuple[int, float | None], length: float | None) -> bool:
    return os.path.getsize(path) <= limit[0] and (limit[1] is None or length is None or length <= limit[1])


def over_limit(path: str, limit: tuple[int, float | None], ffprobe: Tool | None) -> bool:
    if os.path.getsize(path) > limit[0]:
        return True
    return limit[1] is not None and not _fits(path, limit, duration(path, ffprobe))


def _cuts(length: float, target: float, silences: list[float]) -> list[float]:
    """Cut times giving pieces no longer than *target*, each at the latest pause before the ideal cut."""
    cuts: list[float] = []
    at = 0.0
    lookback = min(60.0, target / 4)
    while length - at > target:
        ideal = at + target
        at = max((s for s in silences if ideal - lookback <= s <= ideal and s > at), default=ideal)
        cuts.append(at)
    return cuts


def _pauses(ffmpeg: Tool, path: str) -> list[float]:
    done = ffmpeg.run(["-hide_banner", "-nostats", "-i", path, "-af", "silencedetect=noise=-35dB:d=0.4", "-f", "null",
                       "-"], timeout=300)
    text = done.stderr.decode("utf-8", "replace")
    starts = [float(v) for v in re.findall(r"silence_start: (-?[\d.]+)", text)]
    ends = [float(v) for v in re.findall(r"silence_end: ([\d.]+)", text)]
    return [(max(s, 0.0) + e) / 2 for s, e in zip(starts, ends, strict=False)]


def _too_large(path: str, cap: int, reason: str) -> Transcript:
    return Transcript.failed(f"File too large: {os.path.getsize(path) / _MB:.1f}MB (max {cap / _MB:.0f}MB) and it "
                             f"could not be split: {reason}")


def oversized(path: str, limit: tuple[int, float | None], send: Callable[[str], Transcript], ffmpeg: Tool | None,
              ffprobe: Tool | None) -> Transcript:
    """Fit *path* under *limit*: re-encode, else split at pauses near the limit and send each piece."""
    if ffmpeg is None:
        return _too_large(path, limit[0], "ffmpeg was not found")
    with tempfile.TemporaryDirectory(prefix="hermes-stt-split-", ignore_cleanup_errors=True) as work:
        compact, error = transcode(path, work, ffmpeg)
        if error or not compact:
            return _too_large(path, limit[0], error or "re-encoding produced no file")
        length = duration(compact, ffprobe)
        if _fits(compact, limit, length):
            return send(compact)
        if not length:
            return _too_large(path, limit[0], "its duration could not be read")
        target = limit[0] * 0.9 * length / os.path.getsize(compact)
        target = min(target, limit[1] * 0.9) if limit[1] else target
        pattern = os.path.join(work, "part%03d.m4a")
        ffmpeg.run(["-y", "-loglevel", "error", "-i", compact, "-vn", "-c", "copy", "-f", "segment", "-segment_times",
                    ",".join(f"{c:.3f}" for c in _cuts(length, target, _pauses(ffmpeg, compact))),
                    "-reset_timestamps", "1", pattern], timeout=300)
        parts = sorted(os.path.join(work, n) for n in os.listdir(work) if n.startswith("part"))
        return _join(parts, send)


def _join(parts: list[str], send: Callable[[str], Transcript]) -> Transcript:
    texts: list[str] = []
    provider: str | None = ""
    for index, part in enumerate(parts, start=1):
        result = send(part)
        provider = result.provider or provider
        if result.no_speech:
            continue
        if not result.success:
            return Transcript.failed(f"Segment {index}/{len(parts)} failed: {result.error or 'unknown error'}",
                                     provider)
        if (text := result.transcript.strip()) and not hallucination(text):
            texts.append(text)
    if not texts:
        return Transcript.failed("Transcription returned an empty transcript", provider, no_speech=True)
    return Transcript(True, " ".join(texts), provider, segments=len(parts))
