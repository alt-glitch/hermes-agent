"""All 21 FAL video families and representative OpenRouter capabilities against main's own builders."""

import dataclasses
from pathlib import Path

from baseline import requires_baseline, run_baseline

from hermes.core.json import JsonObject
from hermes.tools.media.video import fal, jobs, shapes
from hermes.tools.specs import family_schemas, video_capabilities, video_models

_MAIN = r"""
import json, sys
from plugins.video_gen import fal, openrouter, deepinfra
from tools import video_generation_tool as tool
cases = json.load(sys.stdin)
schemas, payloads = {}, {}
for model, family in fal.FAL_FAMILIES.items():
    fal._resolve_family = lambda unused: (model, family)
    tool._read_configured_video_model = lambda: model
    tool._resolve_active_provider = fal.FALVideoGenProvider
    schemas[model] = {"name":"video_generate", **tool._build_dynamic_video_schema()}
    payloads[model] = [fal._build_payload(family, **row) for row in cases["fal"]]
router = openrouter.OpenRouterVideoGenProvider()
router._catalog = lambda: openrouter._FALLBACK_CATALOG
router._configured_model = lambda: openrouter.DEFAULT_MODEL
tool._read_configured_video_model = lambda: None
tool._resolve_active_provider = lambda: router
schemas["openrouter"] = {"name":"video_generate", **tool._build_dynamic_video_schema()}
deep = deepinfra.DeepInfraVideoGenProvider()
deep.list_models = lambda: []
tool._resolve_active_provider = lambda: deep
schemas["deepinfra"] = {"name":"video_generate", **tool._build_dynamic_video_schema()}
payloads["openrouter"] = [openrouter._build_payload(entry, **row)
                            for entry in cases["catalog"] for row in cases["router"]]
print(json.dumps({"schemas": schemas, "payloads": payloads}))
"""


@requires_baseline
def test_schema_and_payloads(tmp_path: Path) -> None:
    cases = [
        shapes.Generation("mountains", "video", image, ("https://example.org/ref",), duration,
                          "16:9", resolution, "rain", 0, audio)
        for image in (None, "https://example.org/frame.jpg")
        for duration, resolution, audio in ((None, "720p", None), (23, "4K", True), (7, "480p", False),
                                            (3, "1080p", True))
    ]
    catalog: list[JsonObject] = [
        {"id": "video", "supported_durations": [4, 6, 8], "supported_resolutions": ["768p", "480p"],
         "supported_aspect_ratios": ["9:16", "4:3", "1:1"], "generate_audio": True, "seed": True},
        {"id": "video"},
    ]
    rows = [dataclasses.asdict(row) for row in cases]
    main = run_baseline(_MAIN, {
        "fal": [{k: v for k, v in row.items() if k not in ("model", "references", "upscale")} for row in rows],
        "router": [{"reference_image_urls": row["references"],
                    **{k: v for k, v in row.items() if k not in ("references", "negative_prompt", "upscale")}}
                   for row in rows],
        "catalog": catalog,
    })
    schemas, payloads = main["schemas"], main["payloads"]
    spec = family_schemas("media")["video_generate"]
    assert set(schemas) == {*video_models.families(), "deepinfra", "openrouter"}
    for name, schema in schemas.items():
        provider, model = ("fal", name) if name in video_models.families() else (name, None)
        config = {"video_gen": {"provider": provider, "model": model}}
        backend = video_capabilities.active(config, {}, tmp_path)
        assert video_capabilities.render(spec, backend, video_capabilities.Selection.read(config)) == schema, name
    for model, family in video_models.families().items():
        assert [fal.payload(family, request) for request in cases] == payloads[model], model
    assert [jobs.router_payload(request, video_models.RouterModel.read(row))
            for row in catalog for request in cases] == payloads["openrouter"]
