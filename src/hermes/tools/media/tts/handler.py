"""The `text_to_speech` handler: clean the text, split it under the provider's cap, synthesize each piece,
make it a voice bubble where the platform wants Opus, and pack the files under the upload limit.

Result shapes and refusal wording are `main`'s: `{"success": true, "file_path", "file_paths", "media_tag",
"provider", "voice_compatible", ...}`, `{"success": false, "error"}` for a refused output path, and
`{"error", "success": false}` for everything else.
"""

import datetime
import json
import os
import re
import tempfile
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.core.paths import expand_user
from hermes.core.scalars import parse_bool
from hermes.tools.media.tts import audio
from hermes.tools.media.tts import settings as cfg
from hermes.tools.media.tts.spoken import spoken_text
from hermes.tools.media.tts.vendors import Call
from hermes.tools.registry.types import ToolContext
from pm import InstallError

if TYPE_CHECKING:
    from hermes.tools.media.stt import Speech

_MAX_ERROR = 2048
_VOICE_ID = re.compile(r"^[A-Za-z0-9]{8,64}$")
# The gateway reads `MEDIA:<path>` line by line: a filename holding such a directive forges an attachment.
_MEDIA_DIRECTIVE = re.compile(r"media:\s*[`'\"*_]*(?:[`'\"]|[a-z]:[/\\]|~?/)", re.IGNORECASE)
_UNSAFE_PATH = re.compile("[\\x00-\\x1f\\x7f\\x85\\u2028\\u2029]")


def tool_error(message: str) -> str:
    text = message if len(message) <= _MAX_ERROR else message[:_MAX_ERROR] + "… [truncated]"
    return json.dumps({"error": text, "success": False}, ensure_ascii=False)


def refusal(message: str) -> str:
    return json.dumps({"success": False, "error": message}, ensure_ascii=False)


@dataclass(frozen=True, slots=True)
class Clip:
    """One independently playable part of a reply."""

    audio: bytes = field(repr=False)
    mime: str
    text: str = field(repr=False)


class SynthesisError(Exception):
    """A playback failure safe to show on a client, without command output, keys or paths."""


def speech_clips(text: str, ctx: Speech, *, max_bytes: int,
                 check_owner: Callable[[], None] | None = None) -> tuple[Clip, ...]:
    """Render cleaned speech for a client. Send each provider chunk in order, including when
    ffmpeg is absent. The client never receives a local path or a messaging delivery tag."""
    tts = cfg.section(ctx.config.data, "tts")
    name = cfg.provider(tts)
    command = cfg.command_provider(tts, name, cfg.BUILTINS)
    if name not in cfg.BUILTINS and command is None:
        raise SynthesisError(f"TTS provider '{name}' is not configured")
    plan = _Plan(name, command, False, "")
    parts = audio.split_text(text, cfg.max_chars(name, tts))
    if not parts:
        raise SynthesisError("No text to read aloud")
    extension = _command_format(command) if command else "mp3"
    ffmpeg = audio.find_tool("ffmpeg", ctx.environ, ctx.cancel)
    call = Call(tts, ctx.config.user, ctx.environ, ctx.home.path, ctx.cancel, ffmpeg)
    clips: list[Clip] = []
    try:
        engine, provider = _engine(plan, ctx)
    except _Refused as error:
        raise SynthesisError(str(error)) from error
    with tempfile.TemporaryDirectory(dir=ctx.home.mkdir("cache", "voice")) as folder:
        for index, part in enumerate(parts):
            if check_owner is not None:
                check_owner()
            path = str(Path(folder) / f"{index}.{extension}")
            try:
                out, _ = _speak_one(part, path, plan, engine, provider, call)
            except _Refused as error:
                raise SynthesisError(f"Speech synthesis failed. Check the {provider} TTS settings.") from error
            with open(out, "rb") as handle:
                data = handle.read(max_bytes + 1)
            max_bytes -= len(data)
            if max_bytes < 0:
                raise SynthesisError("The audio is too large. Read a shorter reply.")
            # A WAV-native engine without ffmpeg can write RIFF bytes to a .mp3 path.
            kind = audio.sniff(data[:12]) or Path(out).suffix.lstrip(".")
            mime = {"mp3": "audio/mpeg", "opus": "audio/ogg", "m4a": "audio/mp4"}.get(kind, f"audio/{kind}")
            clips.append(Clip(data, mime, part))
    return tuple(clips)


class _Refused(Exception):
    """A piece failed; the message is the tool's final error text."""


@dataclass(frozen=True, slots=True)
class _Plan:
    """What one call speaks with, decided before the first piece."""

    provider: str
    command: Mapping[str, Any] | None
    want_opus: bool
    platform: str      # the messaging platform the audio goes to; "" on a local surface


def text_to_speech(args: Mapping[str, Any], ctx: ToolContext) -> str:
    if args.get("find_voices") is not None:
        return _find_voices(args["find_voices"], ctx)
    text = args.get("text")
    if not isinstance(text, str) or not text.strip():
        return tool_error("Text is required")
    text = spoken_text(text)
    if not text:
        return tool_error("Text is empty after TTS cleanup")
    tts = dict(cfg.section(ctx.config.data, "tts"))
    if (speed := _number(args.get("speed"))) is not None:
        tts["speed"] = max(0.25, min(4.0, speed))
    provider = cfg.provider(tts)
    if error := _voice_override(tts, provider, args.get("voice_id")):
        return error
    command = cfg.command_provider(tts, provider, cfg.BUILTINS)
    pieces = audio.split_text(text, cfg.max_chars(provider, tts))
    if not pieces:
        return tool_error("Text is required")
    platform = "" if ctx.platform.lower() in cfg.LOCAL_SURFACES else ctx.platform.lower()
    plan = _Plan(provider, command, platform in cfg.OPUS_PLATFORMS, platform)
    base = _output_base(args.get("output_path"), plan, ctx)
    if isinstance(base, str):
        return base
    instructions = args.get("instructions") if isinstance(args.get("instructions"), str) else None
    try:
        result = _speak_all(pieces, base, plan, tts, instructions, ctx)
    except _Refused as refused:
        return tool_error(str(refused))
    return json.dumps({
        "success": True, "file_path": result.paths[0], "file_paths": result.paths,
        "media_tag": _media_tag(result.paths, result.voice), "provider": result.provider,
        "voice_compatible": result.voice, "chunk_count": len(pieces), "delivery_file_count": len(result.paths),
        "combined_chunks": result.combined, "delivery_profile": result.delivery.to_json(),
    }, ensure_ascii=False)


def voice_files(text: str, ctx: Speech, platform: str, directory: Path) -> tuple[Path, ...]:
    """A gateway reply in the caller's temporary directory, packed to the platform's audio limits."""
    choices = cfg.section(ctx.config.data, "tts")
    name = cfg.provider(choices)
    command = cfg.command_provider(choices, name, cfg.BUILTINS)
    if name not in cfg.BUILTINS and command is None:
        raise SynthesisError("Unknown voice provider")
    plan = _Plan(name, command, platform in cfg.OPUS_PLATFORMS, platform)
    parts = audio.split_text(spoken_text(text), cfg.max_chars(name, choices))
    if not parts:
        return ()
    ext = _command_format(command) if command else "ogg" if plan.want_opus and name in cfg.NATIVE_OPUS else "mp3"
    try:
        result = _speak_all(parts, directory / f"reply.{ext}", plan, choices, None, ctx)
    except _Refused:
        raise SynthesisError("Could not synthesize a voice reply.") from None
    return tuple(Path(path) for path in result.paths)


def _number(raw: Any) -> float | None:
    if raw is None or isinstance(raw, bool):
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def _voice_override(tts: dict[str, Any], provider: str, raw: Any) -> str | None:
    """A per-call ElevenLabs `voice_id`; ignored for any other provider (a schema cached before a provider
    switch may still send it, and it must not fail the speech)."""
    voice = str(raw or "").strip()
    if not voice or provider != "elevenlabs":
        return None
    if not _VOICE_ID.match(voice):
        return tool_error(f"Invalid ElevenLabs voice_id {voice!r}: use a voice_id returned by find_voices.")
    tts["elevenlabs"] = {**cfg.section(tts, "elevenlabs"), "voice_id": voice}
    return None


def _find_voices(find: Any, ctx: ToolContext) -> str:
    if not isinstance(find, dict):
        return tool_error("find_voices must be an object, e.g. {\"query\": \"orc\"}")
    tts = cfg.section(ctx.config.data, "tts")
    if cfg.provider(tts) != "elevenlabs":
        return tool_error("find_voices needs tts.provider: elevenlabs")
    key = cfg.env(ctx.environ, "ELEVENLABS_API_KEY")
    if not key:
        return tool_error("ELEVENLABS_API_KEY not set. Get one at https://elevenlabs.io/")
    from hermes.tools.media.tts.voices import search

    return search(find, cfg.section(tts, "elevenlabs"), key, ctx.environ, ctx.cancel)


def _audio_dir(ctx: ToolContext) -> Path:
    """`audio_cache/` while an old install still keeps files there, else `cache/audio/`."""
    home = Path(os.fspath(ctx.home))
    legacy = home / "audio_cache"
    try:
        if legacy.is_dir() and any(legacy.iterdir()):
            return legacy
    except OSError:
        pass
    return home / "cache" / "audio"


def _command_format(entry: Mapping[str, Any]) -> str:
    from hermes.tools.media.tts.local import command_format

    return command_format(entry)


def _output_base(raw: Any, plan: _Plan, ctx: ToolContext) -> Path | str:
    """The output file, or the refusal: control characters, a media directive, `..`, a protected place."""
    if raw:
        given = str(raw)
        if _UNSAFE_PATH.search(given):
            return refusal("output_path contains control characters or line separators; use a plain filesystem path")
        if _MEDIA_DIRECTIVE.search(given):   # before any message that echoes the path
            return refusal("output_path must not contain a media directive (MEDIA:<path>)")
        if ".." in Path(given).parts:
            return refusal(f"output_path contains '..' traversal component: {given}. Use an absolute path or one "
                           "relative to the current directory without '..'.")
        path = Path(expand_user(given, ctx.environ))
        path = path if path.is_absolute() else ctx.workdir / path
        if plan.command is not None:
            path = path.with_suffix("." + _command_format(plan.command))
        if _protected(given, path, ctx):
            return refusal(f"output_path targets a protected credential or system path: {path}. "
                           "Choose a normal audio output location.")
    else:
        if plan.command is not None:
            ext = _command_format(plan.command)
        else:
            ext = "ogg" if plan.want_opus and plan.provider in cfg.NATIVE_OPUS else "mp3"
        path = _audio_dir(ctx) / f"tts_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S_%f')}.{ext}"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _protected(raw: str, path: Path, ctx: ToolContext) -> bool:
    """The file tools' write guards, plus credential files and key directories a voice file never belongs in."""
    from hermes.tools.files import paths

    resolved = path.resolve()
    if paths.write_block_error(raw, resolved, ctx) or paths.is_secret_file(str(resolved)):
        return True
    user = Path(expand_user("~", ctx.environ)).resolve()
    keys = [user / ".ssh", user / ".gnupg", user / ".aws"]
    home = Path(os.fspath(ctx.home)).resolve()
    return any(resolved == k or k in resolved.parents for k in keys) or resolved.name in {
        ".netrc", ".pgpass", ".npmrc", ".pypirc", ".git-credentials"} or resolved in {
        home / "auth.json", home / ".anthropic_oauth.json"}


@dataclass(frozen=True, slots=True)
class _Delivered:
    paths: list[str]
    provider: str
    voice: bool
    combined: bool
    delivery: audio.Delivery


def _speak_all(pieces: list[str], base: Path, plan: _Plan, tts: Mapping[str, Any], instructions: str | None,
               ctx: Speech) -> _Delivered:
    ffmpeg = audio.find_tool("ffmpeg", ctx.environ, ctx.cancel)
    call = Call(tts, ctx.config.user, ctx.environ, Path(os.fspath(ctx.home)), ctx.cancel, ffmpeg, instructions)
    delivery = audio.Delivery.of(plan.platform, tts)
    made: set[str] = set()
    final: list[str] = []
    provider = plan.provider
    try:
        engine, provider = _engine(plan, ctx)
        encoded, voice = _speak_pieces(pieces, base, plan, engine, provider, call, made)
        final, combined = audio.deliver(encoded, base.with_suffix(Path(encoded[0]).suffix), delivery, ffmpeg, voice)
        return _Delivered(final, provider, voice, combined, delivery)
    except _Refused:
        raise
    except ValueError as error:
        raise _Refused(f"TTS delivery error ({provider}): {error}") from error
    except Exception as error:
        raise _Refused(f"TTS long-form generation failed ({provider}): {error}") from error
    finally:
        keep = {os.path.abspath(p) for p in final}
        for path in made:
            if os.path.abspath(path) not in keep:
                audio.remove(path)


def _media_tag(paths: list[str], voice: bool) -> str:
    """`MEDIA:<path>` lines; `[[audio_as_voice]]` asks the platform for a voice bubble."""
    tag = "\n".join(f"MEDIA:{path}" for path in paths)
    return f"[[audio_as_voice]]\n{tag}" if voice else tag


Speaker = Callable[[Any, str, str], str]


def _engine(plan: _Plan, ctx: Speech) -> tuple[Speaker, str]:
    """The function that speaks one piece, and the provider name the result reports. Raises `_Refused` with
    the first piece's failure when the engine cannot run."""
    from hermes.tools.media.tts import local as _local
    from hermes.tools.media.tts.vendors import SPEAKERS

    name = plan.provider
    if plan.command is not None:
        entry = plan.command
        return (lambda call, text, out: _local.speak_command(call, text, out, name, entry)), name
    if name in SPEAKERS:
        return SPEAKERS[name], name
    local = {"neutts": _local.speak_neutts, "kittentts": _local.speak_kittentts, "piper": _local.speak_piper}
    if name in local:
        if not ctx.packages.available(cfg.EXTRAS[name]):
            raise _Refused(f"TTS chunk 1 failed ({name}): {_local.local_missing(name)}")
        return local[name], name
    if _installed(ctx, "edge-tts"):      # edge, and any unknown name, take the free default
        return _local.speak_edge, name
    if ctx.packages.available("neutts"):
        return _local.speak_neutts, "neutts"
    raise _Refused(f"TTS chunk 1 failed ({name}): No TTS provider available. Enable Edge TTS with: hermes pm "
                   "install --extra edge-tts or run 'hermes setup tts' and choose NeuTTS for local synthesis.")


def _installed(ctx: Speech, extra: str) -> bool:
    if ctx.packages.available(extra):
        return True
    try:
        ctx.packages.ensure(extra)
    except InstallError:
        return False  # the refusal that follows names the extra to install
    return ctx.packages.available(extra)


def _speak_pieces(pieces: list[str], base: Path, plan: _Plan, engine: Speaker, provider: str, call: Any,
                  made: set[str]) -> tuple[list[str], bool]:
    """Each piece into `<base>.chunkNNN<ext>` (or `<base>` alone); returns the encoded files and whether
    every one is a voice bubble. A path that already exists is written beside, never truncated."""
    encoded: list[str] = []
    voices: list[bool] = []
    for index, piece in enumerate(pieces, start=1):
        path = base if len(pieces) == 1 else base.with_name(f"{base.stem}.chunk{index:03d}{base.suffix}")
        if os.path.lexists(path):
            path = path.with_name(f".{path.stem}.{uuid.uuid4().hex}{path.suffix}")
        made.add(str(path))
        try:
            out, voice = _speak_one(piece, str(path), plan, engine, provider, call)
        except _Refused as refused:
            raise _Refused(f"TTS chunk {index} failed ({provider}): {refused}") from refused
        made.add(out)
        encoded.append(out)
        voices.append(voice)
    return encoded, all(voices)


def _speak_one(text: str, out: str, plan: _Plan, engine: Speaker, provider: str, call: Any) -> tuple[str, bool]:
    try:
        out = engine(call, text, out)
        if not os.path.exists(out) or os.path.getsize(out) == 0:
            raise _Refused(f"TTS generation produced no output (provider: {provider})")
        out = audio.repair_ogg(out, call.ffmpeg)
        return _voice_bubble(out, provider, plan, call.ffmpeg)
    except _Refused:
        raise
    except ValueError as error:
        raise _Refused(f"TTS configuration error ({provider}): {error}") from error
    except FileNotFoundError as error:
        raise _Refused(f"TTS dependency missing ({provider}): {error}") from error
    except Exception as error:
        raise _Refused(f"TTS generation failed ({provider}): {error}") from error


def _voice_bubble(path: str, provider: str, plan: _Plan, ffmpeg: Any) -> tuple[str, bool]:
    """Whether the file can be a voice bubble, converting to Opus where that is what it takes. Command
    providers opt in with `voice_compatible`; native-Opus vendors qualify when they wrote `.ogg`."""
    from hermes.tools.media.tts.audio import to_opus

    if plan.command is not None:
        if not parse_bool(plan.command.get("voice_compatible", False), False):
            return path, False
        path = path if path.endswith(".ogg") else (to_opus(path, ffmpeg) or path)
        return path, path.endswith(".ogg")
    if provider not in cfg.BUILTINS:
        return path, False
    if plan.want_opus and provider in cfg.FFMPEG_OPUS and not path.endswith(".ogg"):
        opus = to_opus(path, ffmpeg)
        return (opus, True) if opus else (path, False)
    return path, provider in cfg.NATIVE_OPUS and plan.want_opus and path.endswith(".ogg")
