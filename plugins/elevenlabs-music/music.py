"""The ElevenLabs Music tools.

Billed calls (compose, compose plan, upload, stems, video) run as background jobs (`jobs.py`): the handler checks
every argument and setting, starts the job, waits inline as long as the surface allows and returns either the
finished result or the job id with what to do next. Free calls (draft plan, finetunes) answer directly.

Files land in the profile's `cache/generated/audio/` (a folder the gateway delivers from, outside the transient caches
it sweeps); every result carries `MEDIA:<path>` lines the model puts in its reply to deliver them. Settings and the key
are read on every call, so a gateway serving several profiles answers each with its own.
"""

import datetime
import io
import re
import unicodedata
import uuid
import zipfile
from collections.abc import Callable, Mapping
from functools import wraps
from pathlib import Path

from hermes_plugin import JsonValue, Plugin, ToolCall, ToolError

from . import audio_length, inputs, library
from .elevenlabs_api import (
    FORMATS,
    LEGACY_FORMATS,
    MODELS,
    PLAN_MODELS,
    Request,
    Settings,
    api_key,
    call,
    ok,
    read_settings,
    split_multipart,
)
from .jobs import NO_RETRY, Failure, Jobs, Record, elapsed

type Args = Mapping[str, JsonValue]
type Handler = Callable[[Args, ToolCall], JsonValue]

COMPOSE, COMPOSE_PLAN, STEMS, FROM_VIDEO = ("elevenlabs_music_compose", "elevenlabs_music_compose_plan",
                                            "elevenlabs_music_stems", "elevenlabs_music_from_video")
# Surfaces where a person waits at a local app and a long tool call is fine. Anything else is a chat app (Telegram,
# Discord, Slack, ...), where the chat should not sit silent for a whole generation.
LOCAL_SURFACES = {"", "cli", "tui", "desktop", "acp", "cron", "api_server", "webhook", "kanban", "local"}
LOCAL_WAIT_SECONDS = 280.0
SONG_DEADLINE = 900.0
EXT_BY_TYPE = {"audio/mpeg": "mp3", "audio/mp3": "mp3", "audio/ogg": "opus", "audio/opus": "opus", "audio/wav": "wav",
               "audio/x-wav": "wav", "audio/flac": "flac", "audio/aac": "aac", "audio/mp4": "m4a"}
STEM_EXTS = {"mp3", "opus", "wav", "flac", "m4a", "aac", "ogg"}
MAX_STEM_TOTAL = 400 * 1024 * 1024


def is_chat_app(surface: str) -> bool:
    return surface not in LOCAL_SURFACES


def _estimate(seconds: float | None) -> float:
    # Measured end to end: 6-30 s songs took 3-5 s; generation runs well under real time.
    return 5 + 0.2 * (seconds if seconds else 120)


def slug(text: str) -> str:
    """A filename-safe label in any script: letters, digits and their combining marks kept, every other run of
    characters one dash."""
    text = unicodedata.normalize("NFC", (text or "").lower())
    kept = "".join(ch if ch.isalnum() or unicodedata.category(ch).startswith("M") else "-" for ch in text)
    return re.sub(r"-+", "-", kept).strip("-")[:48] or "track"


def _save(plugin: Plugin, audio: bytes, prefix: str, label: str, ext: str, track_id: str) -> Path:
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    path = library.audio_dir(plugin) / f"{prefix}_{slug(label)}_{stamp}_{track_id}.{ext}"
    with open(path, "xb") as handle:  # never overwrite: the id makes a clash a bug, not data loss
        handle.write(audio)
    return path


def _jobs(plugin: Plugin) -> Jobs:
    state = plugin.state
    if not isinstance(state, Jobs):
        raise Failure("the music plugin did not finish starting; start the request again")
    return state


def _dict(value: JsonValue) -> dict[str, JsonValue]:
    return value if isinstance(value, dict) else {}


def _int(value: JsonValue) -> int:
    """A number ElevenLabs or our own record holds, as `int()` reads it (a missing one is 0)."""
    if value is None:
        return 0
    if isinstance(value, int | float | str):
        return int(value)
    raise ValueError(f"{value!r} is not a number")


def _sections(plan: Mapping[str, JsonValue]) -> list[JsonValue]:
    """Each chunk's label and time range in the finished song: what an edit keeps or regenerates."""
    out: list[JsonValue] = []
    at = 0
    chunks = plan.get("chunks")
    for index, chunk in enumerate(chunks if isinstance(chunks, list) else []):
        if not isinstance(chunk, dict):
            continue
        span = chunk.get("range")
        if "range" in chunk and isinstance(span, dict):
            length = _int(span.get("end_ms", 0)) - _int(span.get("start_ms", 0))
            label = "kept slice"
        else:
            length = _int(chunk.get("duration_ms") or 0)
            first = str(chunk.get("text") or "").split("\n", 1)[0].strip()
            label = first[1:-1] if first.startswith("[") and first.endswith("]") else (first[:40] or "section")
        out.append({"index": index, "label": label, "start_ms": at, "end_ms": at + length})
        at += length
    return out


def _lyrics(plan: Mapping[str, JsonValue]) -> str:
    chunks = plan.get("chunks")
    return "\n\n".join(str(c.get("text") or "").strip() for c in (chunks if isinstance(chunks, list) else [])
                       if isinstance(c, dict) and c.get("text")).strip()


def _song_result(plugin: Plugin, settings: Settings, metadata: Mapping[str, JsonValue], audio: bytes,
                 song_id: str | None, meta: Mapping[str, JsonValue], session_id: str) -> dict[str, JsonValue]:
    """Save a `/v1/music/detailed` answer and record it; the tool's result."""
    song = _dict(metadata.get("song_metadata"))
    plan = _dict(metadata.get("composition_plan"))
    ext = FORMATS[settings.output_format]
    track_id = uuid.uuid4().hex[:12]
    title = str(song.get("title") or "").strip()
    parent = _dict(meta.get("parent"))
    if not title and parent.get("title"):
        title = f"{parent['title']} (edit)"
    path = _save(plugin, audio, "music", title or str(meta.get("prompt") or "") or "song", ext, track_id)
    length = audio_length.seconds(audio, ext)
    model = str(meta["model"])
    stored = bool(song_id) and settings.store_for_editing and model in PLAN_MODELS
    record: dict[str, JsonValue] = {
        "id": track_id, "kind": "song", "tool": meta["tool"], "title": title or None,
        "prompt": meta.get("prompt"), "description": song.get("description"), "genres": song.get("genres"),
        "languages": song.get("languages"), "explicit": song.get("is_explicit"), "model": model,
        "instrumental": meta.get("instrumental"), "finetune_id": meta.get("finetune_id"), "seed": meta.get("seed"),
        "requested_seconds": meta.get("requested_seconds"), "length_seconds": length,
        "output_format": settings.output_format, "file_name": path.name, "bytes": len(audio), "song_id": song_id,
        "stored_for_editing": stored, "parent_id": parent.get("id"), "session_id": session_id or None,
    }
    library.record(plugin, record, {"composition_plan": plan, "song_metadata": song,
                                    "words_timestamps": metadata.get("words_timestamps") or []})
    result: dict[str, JsonValue] = {
        "success": True, "track_id": track_id, "title": record["title"], "description": record["description"],
        "genres": record["genres"], "file_path": str(path), "media_tag": f"MEDIA:{path}",
        "length_seconds": length, "requested_seconds": meta.get("requested_seconds"), "model": model,
        "output_format": settings.output_format, "bytes": len(audio), "elevenlabs_song_id": song_id,
        "stored_for_editing": stored, "sections": _sections(plan), "lyrics": _lyrics(plan) or None,
        "composition_plan": plan or None,
    }
    if not stored:
        why = "store_for_editing is off" if model in PLAN_MODELS else "music_v1 songs cannot be edited"
        result["editing_note"] = (f"Not stored at ElevenLabs for editing ({why}), so its slices cannot be "
                                  "reused; elevenlabs_music_upload can store the file.")
    return result


def _pending(record: Record, chat_app: bool, rearm: bool = True) -> dict[str, JsonValue]:
    job_id = record["id"]
    left = _int(record.get("est_seconds") or 60) - int(elapsed(record))
    remaining = max(15, left)
    view: dict[str, JsonValue] = {
        "success": True, "status": "running", "job_id": job_id, "label": record.get("label"),
        "elapsed_seconds": round(elapsed(record)),
        "estimated_seconds_left": left if left > 0 else "past the estimate, any moment now"}
    if chat_app and not rearm:
        # A quick "is it done?" check: the wake armed when the job started still delivers it.
        view["next_step"] = ("Still generating. Tell the user in one line. The wake armed when it started will deliver "
                             "it: do not arm another wake, and never start the same request again (it would bill "
                             "twice).")
    elif chat_app:
        sleep = min(600, remaining + 10)
        view["next_step"] = (
            f"Still generating in the background. Now, in this same turn: (1) arm a wake with "
            f"terminal(command=\"sleep {sleep} && echo elevenlabs music job {job_id}\", background=true, "
            f"notify=true), writing no message before it; (2) then, as your only reply, tell the user in one line that "
            f"it started and you'll send it here in about {remaining} s, and end your turn. When the wake arrives, "
            f"call elevenlabs_music_job with job_id \"{job_id}\" and wait_seconds 60, then send each media_tag line. "
            f"If the user asks meanwhile, check with wait_seconds 0. If the terminal tool or its notifications are "
            f"unavailable here, call elevenlabs_music_job with wait_seconds 240 instead. Never start the same request "
            f"again: it would bill twice.")
    else:
        view["next_step"] = (f"Still generating. Call elevenlabs_music_job with job_id \"{job_id}\" and "
                             f"wait_seconds 240 to wait for it. Never start the same request again: it would bill "
                             f"twice.")
    return view


def job_view(jobs: Jobs, record: Record | None, chat_app: bool, rearm: bool = True) -> dict[str, JsonValue]:
    if record is None:
        raise ToolError("No music job with that id in this profile (job records are kept for 7 days).")
    status = record.get("status")
    result = record.get("result")
    if status == "done" and isinstance(result, dict):
        return {**result, "job_id": record["id"]}
    if status == "failed":
        raise ToolError(f"Music job {record['id']} ({record.get('label')}) failed: {record.get('error')}")
    if jobs.lost(record):
        raise ToolError(f"Music job {record['id']} ({record.get('label')}) was interrupted (Hermes restarted while it "
                        f"ran) and left no result. ElevenLabs may still have billed it; tell the user before trying "
                        f"again.")
    return _pending(record, chat_app, rearm)


def _start(tool: ToolCall, kind: str, label: str, estimate: float, work: Callable[[], Record],
           settings: Settings) -> dict[str, JsonValue]:
    jobs = _jobs(tool.plugin)
    chat_app = is_chat_app(tool.surface)
    job_id = jobs.start(kind, label, estimate, work, tool.session_id)
    wait = settings.chat_app_wait_seconds if chat_app else LOCAL_WAIT_SECONDS
    return job_view(jobs, jobs.wait(job_id, wait), chat_app)


def _guarded(handler: Handler) -> Handler:
    """An argument or setting the model or the user must fix, or a request that failed, as the tool's error."""
    @wraps(handler)
    def run(args: Args, tool: ToolCall) -> JsonValue:
        try:
            return handler(args, tool)
        except (ValueError, Failure) as exc:
            raise ToolError(str(exc)) from None
    return run


def _song_job(tool: ToolCall, settings: Settings, body: dict[str, JsonValue],
              meta: dict[str, JsonValue]) -> Callable[[], Record]:
    plugin = tool.plugin

    def work() -> Record:
        response = ok(call(plugin, settings, "POST", "/v1/music/detailed", deadline=SONG_DEADLINE,
                           request=Request(params={"output_format": settings.output_format}, json=body)))
        metadata, audio = split_multipart(response)
        return _song_result(plugin, settings, metadata, audio, response.headers.get("song-id") or None, meta,
                            tool.session_id)

    return work


# ── Compose ──────────────────────────────────────────────────────────────────


@_guarded
def compose(args: Args, tool: ToolCall) -> JsonValue:
    settings = read_settings(tool.plugin)
    prompt = inputs.text(args, "prompt", inputs.MAX_PROMPT_CHARS, required=True) or ""
    length = inputs.number(args, "length_seconds", inputs.MIN_SONG_SECONDS, inputs.MAX_SONG_SECONDS)
    model = inputs.choice(args, "model", MODELS, settings.model) or settings.model
    instrumental = inputs.flag(args.get("instrumental"), "instrumental")
    finetune = inputs.finetune(args)
    api_key(tool.plugin)  # a missing key fails here, before a job exists
    body: dict[str, JsonValue] = {"prompt": prompt, "model_id": model, "force_instrumental": instrumental,
                                  "store_for_inpainting": settings.store_for_editing and model in PLAN_MODELS,
                                  "with_timestamps": True}
    if length is not None:
        body["music_length_ms"] = round(length * 1000)
    if finetune:
        body["finetune_id"] = finetune
    meta: dict[str, JsonValue] = {"tool": COMPOSE, "prompt": prompt, "model": model, "instrumental": instrumental,
                                  "finetune_id": finetune, "requested_seconds": length}
    return _start(tool, "song", prompt[:80], _estimate(length), _song_job(tool, settings, body, meta), settings)


def _source_track(plugin: Plugin, chunks: list[dict[str, JsonValue]]) -> library.Row | None:
    """The library record of the first stored song a plan reuses (kept slice or conditioning reference), so an edit
    is listed under that song's title."""
    ids = [c.get("song_id") or _dict(c.get("conditioning_ref")).get("song_id") for c in chunks]
    wanted = next((i for i in ids if i), None)
    if not wanted:
        return None
    return next((row for row in library.read_all(plugin) if row.get("song_id") == wanted), None)


@_guarded
def compose_plan(args: Args, tool: ToolCall) -> JsonValue:
    settings = read_settings(tool.plugin)
    chunks, total_ms = inputs.chunks(args.get("chunks"))
    default_model = settings.model if settings.model in PLAN_MODELS else PLAN_MODELS[-1]
    model = inputs.choice(args, "model", PLAN_MODELS, default_model) or default_model
    seed = None if args.get("seed") in (None, "") else inputs.integer(args["seed"], "seed", 0, 2147483647)
    finetune = inputs.finetune(args)
    api_key(tool.plugin)
    body: dict[str, JsonValue] = {"composition_plan": {"chunks": list(chunks)}, "model_id": model,
                                  "store_for_inpainting": settings.store_for_editing, "with_timestamps": True}
    if seed is not None:
        body["seed"] = seed
    if finetune:
        body["finetune_id"] = finetune
    first = next((str(c["text"]).split("\n", 1)[0] for c in chunks if "text" in c), "plan")
    styles = next((", ".join(c["positive_styles"][:6]) for c in chunks if "positive_styles" in c), "")
    meta: dict[str, JsonValue] = {"tool": COMPOSE_PLAN, "prompt": styles or first, "model": model, "seed": seed,
                                  "finetune_id": finetune, "requested_seconds": total_ms / 1000,
                                  "parent": _source_track(tool.plugin, chunks)}
    return _start(tool, "song", f"plan, {len(chunks)} chunks, {total_ms / 1000:g} s", _estimate(total_ms / 1000),
                  _song_job(tool, settings, body, meta), settings)


@_guarded
def draft_plan(args: Args, tool: ToolCall) -> JsonValue:
    settings = read_settings(tool.plugin)
    prompt = inputs.text(args, "prompt", inputs.MAX_PROMPT_CHARS, required=True)
    length = inputs.number(args, "length_seconds", inputs.MIN_SONG_SECONDS, inputs.MAX_SONG_SECONDS)
    default_model = settings.model if settings.model in PLAN_MODELS else PLAN_MODELS[-1]
    model = inputs.choice(args, "model", PLAN_MODELS, default_model)
    body: dict[str, JsonValue] = {"prompt": prompt, "model_id": model}
    if length is not None:
        body["music_length_ms"] = round(length * 1000)
    source: list[dict[str, JsonValue]] = []
    if args.get("source_chunks") not in (None, []):
        source, _total = inputs.chunks(args["source_chunks"])
        body["source_composition_plan"] = {"chunks": list(source)}
    plan = ok(call(tool.plugin, settings, "POST", "/v1/music/plan", deadline=120, request=Request(json=body))).json()
    if not isinstance(plan, dict) or not isinstance(plan.get("chunks"), list):
        raise Failure("ElevenLabs returned a plan this tool cannot read")
    sections = _sections(plan)
    total = _int(_dict(sections[-1]).get("end_ms")) / 1000 if sections else 0.0
    out: dict[str, JsonValue] = {
        "success": True, "model": model, "total_seconds": total,
        "chunks": plan["chunks"], "sections": sections, "billed": False,
        "next_step": "Show the user the sections and lyrics; after any edits, pass chunks (and this model) to "
                     "elevenlabs_music_compose_plan to make it."}
    returned = plan["chunks"]
    if (any("song_id" in c for c in source) and isinstance(returned, list)
            and not any(isinstance(c, dict) and "song_id" in c for c in returned)):
        out["note"] = ("ElevenLabs returned new-audio chunks in place of the kept slices; put the original "
                       "{song_id, range} chunks back before elevenlabs_music_compose_plan to keep that audio.")
    return out


@_guarded
def finetunes(args: Args, tool: ToolCall) -> JsonValue:
    settings = read_settings(tool.plugin)
    params = {"page_size": "100"}
    created_by = inputs.choice(args, "created_by", ("self", "workspace", "elevenlabs"), None)
    if created_by:
        params["created_by"] = created_by
    data = ok(call(tool.plugin, settings, "GET", "/v1/music/finetunes", deadline=60,
                   request=Request(params=params))).json()
    rows = data.get("finetunes") if isinstance(data, dict) else None
    if not isinstance(data, dict) or not isinstance(rows, list):
        raise Failure("ElevenLabs returned a finetune list this tool cannot read")
    keep = ("id", "name", "tags", "model_id", "status", "created_by", "primary_genre")
    return {"success": True, "finetunes": [{k: r.get(k) for k in keep} for r in rows if isinstance(r, dict)],
            "more": bool(data.get("has_more"))}


# ── Files as input ───────────────────────────────────────────────────────────


def _source_audio(plugin: Plugin, args: Args, cwd: str) -> tuple[str, bytes, library.Row | None]:
    """`(file name, bytes, source record or None)` from `track_id` or `file_path` (exactly one)."""
    track_id, file_path = args.get("track_id"), args.get("file_path")
    if bool(track_id) == bool(file_path):
        raise ValueError("pass exactly one of track_id (a track from these tools) or file_path (an audio file)")
    if track_id:
        row = library.find(plugin, str(track_id))
        if row is None:
            raise ValueError(f"no track {track_id!r} in this profile's music library")
        path = library.audio_path(plugin, row)
        if path is None:
            raise ValueError(f"track {track_id!r} has no audio file on this machine any more")
    else:
        path = inputs.local_file(file_path, "file_path", inputs.AUDIO_EXTS, inputs.MAX_AUDIO_UPLOAD_BYTES, cwd)
        row = None
    return path.name, path.read_bytes(), row


def _mime(name: str, video: bool = False) -> str:
    ext = name.rsplit(".", 1)[-1].lower()
    if video and ext == "webm":
        return "video/webm"
    return {"aiff": "audio/aiff", "aif": "audio/aiff", "mp3": "audio/mpeg", "wav": "audio/wav", "flac": "audio/flac",
            "ogg": "audio/ogg", "opus": "audio/ogg", "m4a": "audio/mp4", "aac": "audio/aac", "webm": "audio/webm",
            "mp4": "video/mp4", "mov": "video/quicktime", "m4v": "video/mp4", "mkv": "video/x-matroska",
            "avi": "video/x-msvideo"}.get(ext, "application/octet-stream")


@_guarded
def upload(args: Args, tool: ToolCall) -> JsonValue:
    plugin = tool.plugin
    settings = read_settings(plugin)
    name, audio, row = _source_audio(plugin, args, str(tool.cwd))
    if row is not None and row.get("song_id") and row.get("stored_for_editing"):
        raise ValueError(f"track {row['id']} is already stored at ElevenLabs for editing: use elevenlabs_song_id "
                         f"{row['song_id']!r} in elevenlabs_music_compose_plan chunks (uploading it again bills again)")
    extract = inputs.flag(args.get("extract_plan"), "extract_plan", default=True)
    api_key(plugin)
    data = {"with_timestamps": "true"}
    if extract:
        data["extract_composition_plan"] = settings.model if settings.model in PLAN_MODELS else PLAN_MODELS[-1]

    def work() -> Record:
        answer = ok(call(plugin, settings, "POST", "/v1/music/upload", deadline=SONG_DEADLINE,
                         request=Request(data=data, files=[("file", (name, audio, _mime(name)))]))).json()
        if not isinstance(answer, dict) or not answer.get("song_id"):
            raise Failure(f"ElevenLabs accepted the upload (billed) but returned no song id. {NO_RETRY}")
        plan = _dict(answer.get("composition_plan"))
        words = answer.get("words_timestamps")
        return {"success": True, "elevenlabs_song_id": answer["song_id"], "source": row["id"] if row else name,
                "sections": _sections(plan), "lyrics": _lyrics(plan) or None, "composition_plan": plan or None,
                "words": len(words) if isinstance(words, list) else 0,
                "next_step": "Use elevenlabs_song_id in elevenlabs_music_compose_plan chunks (song_id + range) to "
                             "keep, extend or condition on parts of this song."}

    return _start(tool, "upload", f"upload {name}", 30 + len(audio) / 200_000, work, settings)


def _legacy_format(settings: Settings) -> str:
    """The stems and video endpoints accept only 44.1 kHz MP3 / Opus: a 48 kHz MP3 setting maps down."""
    return settings.output_format if settings.output_format in LEGACY_FORMATS else "mp3_44100_192"


def _extract_zip(plugin: Plugin, blob: bytes, prefix: str, label: str, base: Mapping[str, JsonValue],
                 output_format: str, session_id: str) -> list[dict[str, JsonValue]]:
    """Every audio member of a ZIP answer saved as its own track; one entry per file."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(blob))
    except zipfile.BadZipFile:
        raise Failure(f"ElevenLabs returned a damaged ZIP archive. {NO_RETRY}") from None
    members = [m for m in archive.infolist()
               if not m.is_dir() and m.filename.rsplit(".", 1)[-1].lower() in STEM_EXTS]
    if not members:
        raise Failure(f"ElevenLabs' ZIP archive held no audio files (the request was billed). {NO_RETRY}")
    if sum(m.file_size for m in members) > MAX_STEM_TOTAL:
        raise Failure(f"ElevenLabs' ZIP archive unpacks to more than {MAX_STEM_TOTAL // (1024 * 1024)} MB (the request "
                      f"was billed). {NO_RETRY}")
    out: list[dict[str, JsonValue]] = []
    for member in members:
        stem = slug(Path(member.filename).stem)[:24]
        ext = member.filename.rsplit(".", 1)[-1].lower()
        audio = archive.read(member)
        track_id = uuid.uuid4().hex[:12]
        path = _save(plugin, audio, prefix, f"{stem}-{label}", ext, track_id)
        length = audio_length.seconds(audio, ext)
        library.record(plugin, {**base, "id": track_id, "stem": stem, "length_seconds": length,
                                "output_format": output_format, "file_name": path.name, "bytes": len(audio),
                                "session_id": session_id or None})
        out.append({"track_id": track_id, "stem": stem, "file_path": str(path), "media_tag": f"MEDIA:{path}",
                    "length_seconds": length, "bytes": len(audio)})
    return out


@_guarded
def stems(args: Args, tool: ToolCall) -> JsonValue:
    plugin = tool.plugin
    settings = read_settings(plugin)
    name, audio, row = _source_audio(plugin, args, str(tool.cwd))
    variation = {"two": "two_stems_v1", "six": "six_stems_v1"}[inputs.choice(args, "stems", ("two", "six"), "six")
                                                               or "six"]
    output_format = _legacy_format(settings)
    api_key(plugin)
    source = row or {}
    label = str(source.get("title") or source.get("prompt") or Path(name).stem)

    def work() -> Record:
        response = ok(call(plugin, settings, "POST", "/v1/music/stem-separation", deadline=SONG_DEADLINE,
                           request=Request(params={"output_format": output_format},
                                           data={"stem_variation_id": variation},
                                           files=[("file", (name, audio, _mime(name)))])))
        base: dict[str, JsonValue] = {"kind": "stem", "tool": STEMS, "title": source.get("title"),
                                      "prompt": source.get("prompt") or name, "parent_id": source.get("id"),
                                      "model": variation}
        files = _extract_zip(plugin, response.body, "stem", label, base, output_format, tool.session_id)
        return {"success": True, "stems": list(files), "source": source.get("id") or name,
                "media_tags": [f["media_tag"] for f in files]}

    return _start(tool, "stems", f"stems of {label}"[:120], 45 + len(audio) / 100_000, work, settings)


@_guarded
def from_video(args: Args, tool: ToolCall) -> JsonValue:
    plugin = tool.plugin
    settings = read_settings(plugin)
    raw = args.get("video_paths")
    if not isinstance(raw, list) or not 1 <= len(raw) <= 10:
        raise ValueError("video_paths must list 1 to 10 video files")
    paths = [inputs.local_file(p, f"video_paths[{i}]", inputs.VIDEO_EXTS, inputs.MAX_VIDEO_BYTES, str(tool.cwd))
             for i, p in enumerate(raw)]
    if sum(p.stat().st_size for p in paths) > inputs.MAX_VIDEO_BYTES:
        raise ValueError("the videos add up to more than 200 MB; ElevenLabs accepts at most 200 MB in total")
    description = inputs.text(args, "description", inputs.MAX_PROMPT_CHARS)
    tags = inputs.string_list(args.get("tags"), "tags", 10, item_chars=100)
    model = inputs.choice(args, "model", MODELS, settings.model)
    flags = {key: inputs.flag(args.get(key), key) for key in ("add_sfx", "separate_tracks", "use_audio_as_reference")}
    output_format = _legacy_format(settings)
    api_key(plugin)
    data: dict[str, str | list[str]] = {"model_id": str(model), **{k: str(v).lower() for k, v in flags.items()}}
    if description:
        data["description"] = description
    if tags:
        data["tags"] = tags
    label = description or ", ".join(tags) or paths[0].stem

    def work() -> Record:
        files = [("videos", (p.name, p.read_bytes(), _mime(p.name, video=True))) for p in paths]
        response = ok(call(plugin, settings, "POST", "/v1/music/video-to-music", deadline=SONG_DEADLINE,
                           request=Request(params={"output_format": output_format}, data=data, files=files)))
        base: dict[str, JsonValue] = {"kind": "score", "tool": FROM_VIDEO, "prompt": label, "model": model,
                                      "song_id": response.headers.get("song-id") or None}
        ctype = response.headers.get("content-type", "").split(";")[0].strip().lower()
        if ctype == "application/zip" or response.body[:2] == b"PK":
            tracks = _extract_zip(plugin, response.body, "score", label, base, output_format, tool.session_id)
        else:
            ext = EXT_BY_TYPE.get(ctype, FORMATS.get(output_format, "mp3"))
            track_id = uuid.uuid4().hex[:12]
            path = _save(plugin, response.body, "score", label, ext, track_id)
            length = audio_length.seconds(response.body, ext)
            library.record(plugin, {**base, "id": track_id, "length_seconds": length, "output_format": output_format,
                                    "file_name": path.name, "bytes": len(response.body),
                                    "session_id": tool.session_id or None})
            tracks = [{"track_id": track_id, "file_path": str(path), "media_tag": f"MEDIA:{path}",
                       "length_seconds": length, "bytes": len(response.body)}]
        return {"success": True, "tracks": list(tracks), "media_tags": [t["media_tag"] for t in tracks],
                "videos": [p.name for p in paths], "model": model}

    return _start(tool, "score", f"score for {paths[0].name}"[:120],
                  90 + sum(p.stat().st_size for p in paths) / 2_000_000, work, settings)


@_guarded
def job(args: Args, tool: ToolCall) -> JsonValue:
    job_id = args.get("job_id")
    if not isinstance(job_id, str) or not re.fullmatch(r"[0-9a-f]{12}", job_id.strip()):
        raise ValueError("job_id must be the 12-character id a music tool returned")
    wait = inputs.number(args, "wait_seconds", 0, 240) or 0
    jobs = _jobs(tool.plugin)
    # A zero-wait check is the user asking mid-job; a waiting call is the wake turn, which may need to re-arm.
    return job_view(jobs, jobs.wait(job_id.strip(), wait), is_chat_app(tool.surface), rearm=wait > 0)
