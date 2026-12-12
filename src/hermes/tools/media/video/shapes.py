"""The result shapes every video tool answers with, in `main`'s key order: success `{success, video, model,
prompt, modality, aspect_ratio, duration, provider, ...extra}`, failure `{success: false, video: null, error,
error_type, model, prompt, aspect_ratio, provider}`, and the bare `{error}` refusal of a call that never
reached a backend."""

import json
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version

from hermes.core.json import JsonObject, JsonValue


@dataclass(frozen=True, slots=True)
class Generation:
    """video_generate's arguments after parsing (sources already inlined)."""

    prompt: str
    model: str                 # `video_gen.model`, else the backend's default
    image_url: str | None
    references: tuple[str, ...]
    duration: int | None
    aspect_ratio: str
    resolution: str
    negative_prompt: str | None = None
    seed: int | None = None
    audio: bool | None = None
    upscale: bool | None = None


def success(video: str, model: str, prompt: str, modality: str, aspect_ratio: str, duration: JsonValue,
            provider: str, extra: JsonObject) -> JsonObject:
    seconds = as_int(duration) if duration else None
    out: JsonObject = {"success": True, "video": video, "model": model, "prompt": prompt, "modality": modality,
                       "aspect_ratio": aspect_ratio, "duration": seconds or 0, "provider": provider}
    for key, value in extra.items():
        out.setdefault(key, value)
    return out


def failure(error: str, error_type: str, provider: str, *, model: str = "", prompt: str = "",
            aspect_ratio: str = "") -> JsonObject:
    return {"success": False, "video": None, "error": error, "error_type": error_type, "model": model,
            "prompt": prompt, "aspect_ratio": aspect_ratio, "provider": provider}


def refusal(message: str) -> str:
    return json.dumps({"error": message}, ensure_ascii=False)


def dumps(result: JsonObject) -> str:
    """A backend's result as `main` serialized it (non-ASCII escaped)."""
    return json.dumps(result)


def as_int(value: object) -> int | None:
    """An integer from a number or decimal text, as `int()` reads it; None for anything else."""
    if not isinstance(value, int | float | str):
        return None
    try:
        return int(value)
    except (ValueError, OverflowError):
        return None


def user_agent() -> str:
    try:
        return f"Hermes-Agent/{version('hermes-agent')}"
    except PackageNotFoundError:
        return "Hermes-Agent"
