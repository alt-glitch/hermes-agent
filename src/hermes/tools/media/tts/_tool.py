"""The `text_to_speech` handler: clean the text, split it under the provider's cap, synthesize each piece,
make it a voice bubble where the platform wants Opus, and pack the files under the upload limit.

Result shapes and refusal wording are `main`'s: `{"success": true, "file_path", "file_paths", "media_tag",
"provider", "voice_compatible", ...}`, `{"success": false, "error"}` for a refused output path, and
`{"error", "success": false}` for everything else.
"""
from __future__ import annotations

import datetime
import json
import os
import re
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.core.paths import expand_user
from hermes.core.scalars import parse_bool
from hermes.tools.media.tts import _settings as cfg
from hermes.tools.media.tts._spoken import spoken_text
from hermes.tools.types import ToolContext

if TYPE_CHECKING:
    from hermes.tools.media.stt import Speech
    from hermes.tools.media.tts._audio import Delivery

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
    from hermes.tools.media.tts._audio import split_text

    pieces = split_text(text, cfg.max_chars(provider, tts))
    if not pieces:
        return tool_error("Text is required")
    platform = "" if ctx.platform.lower() in cfg.LOCAL_SURFACES else ctx.platform.lower()
    plan = _Plan(provider, command, platform in cfg.OPUS_PLATFORMS, platform)
    base = _output_base(args.get("output_path"), plan, ctx)
    if isinstance(base, str):
        return base
    instructions = args.get("instructions") if isinstance(args.get("instructions"), str) else None
    return result_text(_speak_all(pieces, base, plan, tts, instructions, ctx))


@dataclass(frozen=True, slots=True)
class Spoken:
    """Speech that was made: the files to deliver (one, or several packed under the platform's upload limit)."""

    files: tuple[str, ...]
    provider: str
    voice: bool                         # every file can be a voice bubble
    pieces: int                         # how many pieces the text was split into
    combined: bool                      # pieces were joined into fewer files
    delivery: Delivery                  # the destination's upload limit


@dataclass(frozen=True, slots=True)
class Unspoken:
    """Speech that was not made, and `main`'s words for why."""

    error: str


def result_text(outcome: Spoken | Unspoken) -> str:
    """The tool result `main` returns for *outcome*."""
    if isinstance(outcome, Unspoken):
        return tool_error(outcome.error)
    final = list(outcome.files)
    return json.dumps({
        "success": True, "file_path": final[0], "file_paths": final, "media_tag": _media_tag(final, outcome.voice),
        "provider": outcome.provider, "voice_compatible": outcome.voice, "chunk_count": outcome.pieces,
        "delivery_file_count": len(final), "combined_chunks": outcome.combined,
        "delivery_profile": outcome.delivery.to_json(),
    }, ensure_ascii=False)


def speak(text: str, speech: Speech) -> Spoken | Unspoken:
    """*text* spoken with the profile's `tts.*` as on disk now, outside a tool call (the desktop's voice
    conversation, `voice.speak`): the same cleanup, provider choice, splitting and files the tool makes for a
    local surface, written under the profile's audio cache. The caller owns the files it gets."""
    cleaned = spoken_text(text) if text and text.strip() else ""
    if not cleaned:
        return Unspoken("Text is empty after TTS cleanup" if text and text.strip() else "Text is required")
    tts = dict(cfg.section(speech.config.data, "tts"))
    provider = cfg.provider(tts)
    command = cfg.command_provider(tts, provider, cfg.BUILTINS)
    from hermes.tools.media.tts._audio import split_text

    pieces = split_text(cleaned, cfg.max_chars(provider, tts))
    if not pieces:
        return Unspoken("Text is required")
    plan = _Plan(provider, command, False, "")
    base = _default_base(plan, speech)
    base.parent.mkdir(parents=True, exist_ok=True)
    return _speak_all(pieces, base, plan, tts, None, speech)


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
    from hermes.tools.media.tts._voices import search

    return search(find, cfg.section(tts, "elevenlabs"), key, ctx.environ, ctx.cancel)


def _audio_dir(speech: Speech) -> Path:
    """`audio_cache/` while an old install still keeps files there, else `cache/audio/`."""
    home = Path(os.fspath(speech.home))
    legacy = home / "audio_cache"
    try:
        if legacy.is_dir() and any(legacy.iterdir()):
            return legacy
    except OSError:
        pass
    return home / "cache" / "audio"


def _command_format(entry: Mapping[str, Any]) -> str:
    from hermes.tools.media.tts._local import command_format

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
        path = path if path.is_absolute() else ctx.cwd / path
        if plan.command is not None:
            path = path.with_suffix("." + _command_format(plan.command))
        if _protected(given, path, ctx):
            return refusal(f"output_path targets a protected credential or system path: {path}. "
                           "Choose a normal audio output location.")
    else:
        path = _default_base(plan, ctx)
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _default_base(plan: _Plan, speech: Speech) -> Path:
    if plan.command is not None:
        ext = _command_format(plan.command)
    else:
        ext = "ogg" if plan.want_opus and plan.provider in cfg.NATIVE_OPUS else "mp3"
    return _audio_dir(speech) / f"tts_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S_%f')}.{ext}"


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


def _speak_all(pieces: list[str], base: Path, plan: _Plan, tts: Mapping[str, Any], instructions: str | None,
               speech: Speech) -> Spoken | Unspoken:
    from hermes.tools.media.tts import _audio
    from hermes.tools.media.tts._vendors import Call

    ffmpeg = _audio.find_tool("ffmpeg", speech.environ, speech.cancel)
    call = Call(tts, speech.config.user, speech.environ, Path(os.fspath(speech.home)), speech.cancel, ffmpeg,
                instructions)
    delivery = _audio.Delivery.of(plan.platform, tts)
    made: set[str] = set()
    final: list[str] = []
    provider = plan.provider
    try:
        engine, provider = _engine(plan, speech)
        encoded, voice = _speak_pieces(pieces, base, plan, engine, provider, call, made)
        final, combined = _audio.deliver(encoded, base.with_suffix(Path(encoded[0]).suffix), delivery, ffmpeg, voice)
        return Spoken(tuple(final), provider, voice, len(pieces), combined, delivery)
    except _Refused as refused:
        return Unspoken(str(refused))
    except ValueError as error:
        return Unspoken(f"TTS delivery error ({provider}): {error}")
    except Exception as error:
        return Unspoken(f"TTS long-form generation failed ({provider}): {error}")
    finally:
        keep = {os.path.abspath(p) for p in final}
        for path in made:
            if os.path.abspath(path) not in keep:
                _audio.remove(path)


def _media_tag(paths: list[str], voice: bool) -> str:
    """`MEDIA:<path>` lines; `[[audio_as_voice]]` asks the platform for a voice bubble."""
    tag = "\n".join(f"MEDIA:{path}" for path in paths)
    return f"[[audio_as_voice]]\n{tag}" if voice else tag


Speaker = Callable[[Any, str, str], str]


def _engine(plan: _Plan, ctx: Speech) -> tuple[Speaker, str]:
    """The function that speaks one piece, and the provider name the result reports. Raises `_Refused` with
    the first piece's failure when the engine cannot run."""
    from hermes.tools.media.tts import _local
    from hermes.tools.media.tts._vendors import SPEAKERS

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
    except Exception:
        return False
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
    from hermes.tools.media.tts import _audio

    try:
        out = engine(call, text, out)
        if not os.path.exists(out) or os.path.getsize(out) == 0:
            raise _Refused(f"TTS generation produced no output (provider: {provider})")
        out = _audio.repair_ogg(out, call.ffmpeg)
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
    from hermes.tools.media.tts._audio import to_opus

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
