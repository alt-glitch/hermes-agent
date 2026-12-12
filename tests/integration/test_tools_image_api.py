"""OpenRouter image endpoint routing on synthetic, profile-scoped peers."""

import base64
import json
from dataclasses import replace
from pathlib import Path

from tests.integration.standin_http import Reply, StandIn

from hermes.core.config.store import Config
from hermes.core.home import Home
from hermes.tools import ConversationState, SurfaceContext, ToolContext, build_surface
from hermes.tools.media.image.handler import generate_with
from hermes.tools.net import Endpoints

BASE = "/openrouter.ai/api/v1"


def _context(home: Path, model: str, **options: object) -> ToolContext:
    settings = {"image_gen": {"provider": "openrouter", "model": model, "openrouter": options}}
    env = {"HERMES_HOME": str(home), "HOME": str(home), "OPENROUTER_API_KEY": "synthetic"}
    return ToolContext(Home.at(home), home, env, Config(settings, settings), "s", "cli", ConversationState())


def _call(ctx: ToolContext, api: StandIn, **args: object) -> dict:
    endpoints = Endpoints(api.rebase(["https://openrouter.ai"]))
    return json.loads(generate_with({"prompt": "snow", "aspect_ratio": "portrait", **args}, ctx, endpoints))


def _entry(raw: bytes) -> dict[str, str]:
    return {"b64_json": base64.b64encode(raw).decode(), "media_type": "image/webp"}


def test_image_api_edits_all_references_and_returns_multiple_images(tmp_path: Path) -> None:
    ctx = _context(tmp_path, "openai/gpt-image-1-mini", background="transparent", n=2, output_compression=190)
    surface = build_surface(SurfaceContext(ctx.platform, "example", "custom", False, ctx.config, ctx.environ,
                                           enabled_toolsets=("image_gen",)))
    schema = surface.served("image_generate")
    assert schema and schema["parameters"]["properties"]["reference_image_urls"]["maxItems"] == 16
    with StandIn() as api:
        api.routes[BASE + "/images/generations"] = Reply({
            "data": [_entry(b"first"), _entry(b"second")], "usage": {"total_tokens": 18, "cost": 0.05}})
        assert _call(ctx, api, image_url="missing.jpg")["error_type"] == "io_error" and not api.requests
        outcome = _call(ctx, api, reference_image_urls=["https://example.org/file.jpg"] * 6)
        assert len(api.requests) == 1 and api.requests[0].headers["authorization"] == "Bearer synthetic"
        payload = api.requests[0].json()
        assert payload["aspect_ratio"] == "2:3" and len(payload["input_references"]) == 6
        assert payload["output_compression"] == 100 and payload["background"] == "transparent"
        assert outcome["exact_aspect_ratio"] == "2:3" and outcome["reference_images_used"] == 6
        assert outcome["total_tokens"] == 18 and outcome["cost_usd"] == 0.05 and outcome["modality"] == "image"
        assert Path(outcome["image"]).suffix == ".webp" and Path(outcome["image"]).read_bytes() == b"first"
        assert Path(outcome["additional_images"][0]).read_bytes() == b"second"


def test_unknown_models_require_a_positive_scoped_catalog_match(tmp_path: Path) -> None:
    ctx = _context(tmp_path, "vendor/new")
    with StandIn() as api:
        api.routes[BASE + "/images/models"] = Reply({"data": [{"id": "vendor/new"}]})
        api.routes[BASE + "/images/generations"] = Reply({"data": [_entry(b"new")]})
        result = _call(ctx, api)
        assert result["success"] and "aspect_ratio" not in api.requests[-1].json()
        assert _call(ctx, api)["success"] and len(api.requests) == 3
        ctx = replace(ctx, environ={**ctx.environ, "OPENROUTER_API_KEY": "other"})
        api.routes[BASE + "/images/models"] = Reply({"data": []})
        api.routes[BASE + "/chat/completions"] = Reply({"choices": [{"message": {"images": [
            {"image_url": {"url": "data:image/png;base64,Y2hhdA=="}}]}}]})
        assert Path(_call(ctx, api)["image"]).read_bytes() == b"chat"
        assert api.requests[-2].path.endswith("/images/models")
        assert api.requests[-2].headers["authorization"] == "Bearer other"


def test_validation_never_discloses_keys_or_follows_a_redirect(tmp_path: Path) -> None:
    ctx = _context(tmp_path, "openai/gpt-image-2")
    with StandIn() as api:
        path = BASE + "/images/generations"
        api.routes[path] = Reply({"error": {"name": "ZodError", "message": json.dumps([
            {"path": ["body", "resolution"], "message": "invalid"}])}}, 400)
        assert "body.resolution: invalid" in _call(ctx, api)["error"]
        api.routes[path] = Reply({"error": "synthetic"}, 401)
        result = _call(ctx, api)
        assert "synthetic" not in str(result) and result["error_type"] == "auth_error"
        api.routes[path] = Reply("", 307, {"Location": api.url + "/collector"})
        assert not _call(ctx, api)["success"] and len(api.requests) == 3

