"""Per-model video options shared by schema construction and generation.

FAL publishes different parameter names and limits for each family. OpenRouter serves limits
through its public catalog. Prompt construction reads only the last snapshot in the profile.
"""


import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

from hermes.core.json import JsonObject, as_array, as_object, as_str, as_strings, parse_object

FAL_DEFAULT = "pixverse-v6"
ROUTER_DEFAULT = "minimax/hailuo-3-max"
HEIGHTS = {"480p": 480, "540p": 540, "720p": 720, "768p": 768, "1080p": 1080, "1K": 1024, "2K": 1440, "4K": 2160}


@dataclass(frozen=True, slots=True)
class Family:
    display: str
    text_endpoint: str
    image_endpoint: str
    aspect_ratios: tuple[str, ...]
    resolutions: tuple[str, ...]
    durations: tuple[int, ...]
    audio: bool
    negative: bool
    seed: bool
    audio_native: bool = False
    image_param_key: str = "image_url"
    audio_param_key: str = "generate_audio"
    duration_suffix: str = ""
    duration_int: bool = False
    duration_enum: tuple[int, ...] = ()
    image_drop_keys: tuple[str, ...] = ()
    duration_cap_by_resolution: Mapping[str, int] = field(default_factory=dict)
    resolution_aliases: Mapping[str, str] = field(default_factory=dict)
    static_payload: Mapping[str, str] = field(default_factory=dict)

    def duration(self, requested: int | None, resolution: str) -> int | None:
        if requested is None or not self.durations:
            return None
        if self.duration_enum:
            value = min(self.duration_enum, key=lambda n: abs(n - requested))
        else:
            value = min(max(self.durations), max(requested, min(self.durations)))
        return min(value, self.duration_cap_by_resolution.get(resolution, value))


@cache
def families() -> Mapping[str, Family]:
    path = Path(__file__).resolve().parents[1] / "media" / "video" / "fal.json"
    rows = json.loads(path.read_text(encoding="utf-8"))
    for row in rows.values():
        for key in ("aspect_ratios", "resolutions", "durations", "duration_enum", "image_drop_keys"):
            row[key] = tuple(row.get(key) or ())
    return {key: Family(**row) for key, row in rows.items()}


def fal_name(model: str) -> str | None:
    """Exact name, full endpoint or its parent, then the longest matching path segment."""
    if model in families():
        return model
    for name, family in families().items():
        for endpoint in (family.text_endpoint, family.image_endpoint):
            if endpoint and model in (endpoint, endpoint.rpartition("/")[0]):
                return name
    return max((name for name in families() if name in model.split("/")), key=len, default=None)


@dataclass(frozen=True, slots=True)
class RouterModel:
    id: str
    durations: tuple[int, ...] = ()
    resolutions: tuple[str, ...] = ()
    ratios: tuple[str, ...] = ()
    image: bool = True
    audio: bool = False
    seed: bool = False

    @classmethod
    def read(cls, row: JsonObject) -> RouterModel:
        durations = as_array(row.get("supported_durations")) or []
        return cls(as_str(row.get("id")) or "",
                   tuple(int(d) for d in durations if isinstance(d, (int, float)) and 0 < d < 86400),
                   as_strings(row.get("supported_resolutions")) or (),
                   as_strings(row.get("supported_aspect_ratios")) or (),
                   bool(row.get("supported_frame_images")), bool(row.get("generate_audio")), bool(row.get("seed")))


def snapshot(home: Path, base: str) -> Path:
    endpoint = hashlib.sha256(base.encode()).hexdigest()[:16]
    return home / "cache" / f"openrouter-videos-{endpoint}.json"


def catalog(payload: JsonObject) -> dict[str, RouterModel]:
    entries = as_array(payload.get("data")) or []
    return {model.id: model for entry in entries if (model := RouterModel.read(as_object(entry) or {})).id}


def cached_model(home: Path, base: str, model: str) -> RouterModel:
    try:
        rows = catalog(parse_object(snapshot(home, base).read_bytes()))
        if rows:
            return rows.get(model, RouterModel(model))
    except (OSError, ValueError):
        pass
    if model == ROUTER_DEFAULT:
        return RouterModel(model, tuple(range(5, 16)), ("768p", "480p"), ("21:9", "16:9", "4:3", "1:1", "3:4", "9:16"))
    return RouterModel(model)
