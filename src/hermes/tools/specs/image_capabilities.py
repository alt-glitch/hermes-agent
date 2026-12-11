"""What the configured image model can do, and image_generate's schema as that model's capabilities
render it (an edit argument the model cannot honour is not advertised). Shared by the render and
the handler; light, so a surface build imports no handler module.

Capabilities are data (`catalog.json`, `main`'s model table): the FAL catalog per model, and per
plugin provider its default with per-model exceptions. Which row applies follows dispatch:
`image_gen.provider` unset, `fal` or an unknown name is FAL (by `image_gen.model`, else
`FAL_IMAGE_MODEL`, else the default); a Krea model id under an unset or `nous` provider is Krea;
any other provider is its own row.
"""
from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

# The model table lives with the image tool; reading it here imports nothing of that package.
_CATALOG = Path(__file__).resolve().parents[1] / "media" / "image" / "catalog.json"
_KREA_MODELS = ("krea-3", "krea-2-medium", "krea-2-large", "krea-2-medium-turbo")


@cache
def catalog() -> dict[str, Any]:
    return json.loads(_CATALOG.read_text(encoding="utf-8"))


@dataclass(frozen=True, slots=True)
class Selection:
    provider: str | None      # `image_gen.provider`, stripped; None when unset
    model: str | None         # `image_gen.model`, stripped; None when unset
    scoped_model: str | None = None   # `image_gen.<provider>.model`

    @classmethod
    def read(cls, section: Mapping[str, Any]) -> Selection:
        def text(value: Any) -> str | None:
            return value.strip() if isinstance(value, str) and value.strip() else None
        provider = text(section.get("provider"))
        scoped = section.get(provider) if provider else None
        scoped_model = text(scoped.get("model")) if isinstance(scoped, Mapping) else None
        return cls(provider, text(section.get("model")), scoped_model)


def fal_model(selection: Selection, environ: Mapping[str, str]) -> tuple[str, dict[str, Any]]:
    """The FAL model in effect; an unknown id falls back to the default."""
    models = catalog()["fal_models"]
    wanted = selection.model or (environ.get("FAL_IMAGE_MODEL") or "").strip()
    model = wanted if wanted in models else catalog()["default_model"]
    return model, models[model]


def plugin_name(selection: Selection) -> str | None:
    """The provider row whose capabilities apply; None for the FAL catalog."""
    if selection.provider in (None, "nous") and selection.model in _KREA_MODELS:
        return "krea"
    if selection.provider in (None, "fal"):
        return None
    return selection.provider if selection.provider in catalog()["providers"] else None


def capabilities(selection: Selection, environ: Mapping[str, str]) -> dict[str, Any]:
    name = plugin_name(selection)
    if name is not None:
        row = catalog()["providers"][name]
        model = selection.model or ""
        if ids := row.get("model_ids"):  # Krea: the first id it knows of the stored model, its variable, its own key
            choices = (selection.model, environ.get(row["model_env"]), selection.scoped_model)
            model = next((m.strip() for m in choices if m and m.strip() in ids), "")
        elif env := row.get("model_env"):  # OpenRouter serves the model its own variable names first
            model = (environ.get(env) or "").strip() or selection.scoped_model or model
        return dict(row.get("models", {}).get(model, row["caps"]))
    _, meta = fal_model(selection, environ)
    if meta.get("edit_endpoint"):
        return {"modalities": ["text", "image"], "max_reference_images": int(meta.get("max_reference_images") or 1),
                "supports_upscale": True}
    return {"modalities": ["text"], "max_reference_images": 0, "supports_upscale": True}


def render(fn: dict[str, Any], caps: Mapping[str, Any]) -> dict[str, Any]:
    text = catalog()["render"]
    props = fn["parameters"]["properties"]
    properties: dict[str, Any] = {"prompt": props["prompt"], "aspect_ratio": props["aspect_ratio"]}
    refs = int(caps.get("max_reference_images") or 0)
    if "image" in (caps.get("modalities") or ["text"]):
        if caps.get("source_image_role") == "style":
            lead, clause, refs_text = text["lead_style"], text["edit_clause_style"], text["style_refs_description"]
            properties["prompt"], properties["image_url"] = text["style_prompt"], text["style_image_url"]
        else:
            lead = text["lead_refs"] if refs > 1 else text["lead_edit"]
            clause, refs_text = text["edit_clause"], text["refs_description"]
            properties["image_url"] = text["image_url"]
        if refs > 1:
            properties["reference_image_urls"] = {"type": "array", "items": {"type": "string"}, "maxItems": refs,
                                                  "description": refs_text}
    else:
        lead, clause = text["lead_text"], ""
    if caps.get("supports_upscale"):
        properties["upscale"] = text["upscale"]
    for name in caps.get("creative_controls") or ():
        if name in text["controls"]:
            properties[name] = text["controls"][name]
    return {**fn, "description": text["description"].format(lead=lead, edit_clause=clause),
            "parameters": {"type": "object", "properties": properties, "required": ["prompt"]}}
