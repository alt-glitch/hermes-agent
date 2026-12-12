"""OpenRouter image routing and every curated model's request against the baseline."""

from pathlib import Path

from baseline import requires_baseline, run_baseline

from hermes.core.config.store import Config
from hermes.core.home import Home
from hermes.tools import ConversationState, ToolContext
from hermes.tools.media.image import image_api
from hermes.tools.media.image.providers import Request

_BASELINE = r"""
import json, os, sys
from plugins.image_gen import openrouter as backend
for key in list(os.environ):
    if key.startswith("OPENROUTER_IMAGE_API_"):
        os.environ.pop(key)
cases = json.load(sys.stdin)
rows = {}
for model in [*backend._IMAGE_API_MODELS, "novel/model"]:
    results = []
    for case in cases:
        backend._load_image_gen_config = lambda: {"openrouter": case["options"]}
        results.append(backend._build_image_api_payload(
            model_id=model, prompt="p", semantic_aspect=case["aspect"], references=case["references"],
            config_key="openrouter", kwargs={}))
    rows[model] = results
print(json.dumps(rows))
"""


@requires_baseline
def test_image_api_payloads_and_reductions(tmp_path: Path) -> None:
    cases = [{"aspect": aspect, "references": [f"https://example.org/{i}.png" for i in range(18)], "options": options}
             for aspect in ("portrait", "landscape", "square") for options in (
                 {}, {"quality": "high", "resolution": "1K", "background": "transparent", "seed": 0,
                      "n": 11, "output_compression": 110, "output_format": "webp"},
                 {"quality": "invalid", "aspect_ratio": "19:6", "n": 2},
                 {"aspect_ratio": "1:1", "n": "3", "background": "opaque", "seed": "-1"})]
    baseline = run_baseline(_BASELINE, cases)
    assert set(baseline) == {*image_api.catalog().models, "novel/model"}
    for model, expected in baseline.items():
        for case, result in zip(cases, expected, strict=True):
            ctx = ToolContext(Home.at(tmp_path), tmp_path, {}, Config({"image_gen": {"openrouter": case["options"]}}),
                              "s", "cli", ConversationState())
            request = Request("p", str(case["aspect"]), (), model)
            assert list(image_api.payload(ctx, model, request, [str(v) for v in case["references"]])) == result, model

