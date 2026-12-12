"""Video providers with real queue, polling, content and credential boundaries on loopback peers."""

import json
from dataclasses import replace
from pathlib import Path

from tests.integration.standin_http import Recorded, Reply, StandIn

from hermes.core.config.store import Config
from hermes.core.home import Home
from hermes.tools import ConversationState, SurfaceContext, ToolContext, build_surface
from hermes.tools.media.video import video_generate_with
from hermes.tools.net import Endpoints
from hermes.tools.specs import video_capabilities as caps

ROUTER = "https://openrouter.ai"
FAL = "https://queue.fal.run"
DEEP = "https://api.deepinfra.com"


def _ctx(home: Path, provider: str = "", model: str = "", **env: str) -> ToolContext:
    config = {"video_gen": {"provider": provider, "model": model}}
    return ToolContext(Home.at(home), home, {"HOME": str(home), "HERMES_HOME": str(home), **env},
                       Config(config, config), "s", "cli", ConversationState())


def _schema(ctx: ToolContext) -> dict:
    surface = build_surface(SurfaceContext("cli", "model", "custom", False, ctx.config, ctx.environ,
                                           enabled_toolsets=("video_gen",)))
    fn = surface.served("video_generate")
    return fn["parameters"]["properties"] if fn else {}


def _run(ctx: ToolContext, api: StandIn, **args: object) -> dict:
    return json.loads(video_generate_with({"prompt": "water", **args}, ctx, Endpoints(api.rebase([ROUTER, FAL, DEEP]))))


def test_auto_selection_and_provider_specific_schema(tmp_path: Path) -> None:
    assert not _schema(_ctx(tmp_path))
    assert _schema(_ctx(tmp_path, FAL_KEY="key"))["duration"]["maximum"] == 15
    assert "seed" in _schema(_ctx(tmp_path, DEEPINFRA_API_KEY="key"))
    assert "seed" not in _schema(_ctx(tmp_path, OPENROUTER_API_KEY="key"))
    assert list(_schema(_ctx(tmp_path, XAI_API_KEY="one", FAL_KEY="two"))) == ["prompt"]
    ctx = _ctx(tmp_path, "fal", "bytedance/seedance-2.0/mini/text-to-video", FAL_KEY="key")
    backend = caps.active(ctx.config.data, ctx.environ, tmp_path)
    assert backend and backend.default_model == "seedance-2.0-mini"


def test_fal_uses_resolved_family_and_upscales_only_when_requested(tmp_path: Path) -> None:
    with StandIn() as api:
        ctx = _ctx(tmp_path, "fal", "wan-3.0", FAL_KEY="synthetic")
        base = api.base(FAL)
        for endpoint, job in (("alibaba/wan-3.0/image-to-video", "video"), ("fal-ai/seedvr/upscale/video", "up")):
            api.routes[f"POST /queue.fal.run/{endpoint}"] = Reply({"request_id": job, "status_url": f"{base}/{job}/s",
                                                                  "response_url": f"{base}/{job}"})
            api.routes[f"/queue.fal.run/{job}/s"] = Reply({"status": "COMPLETED"})
            api.routes[f"/queue.fal.run/{job}"] = Reply({"video": {"url": f"https://cdn.example/{job}.mp4",
                                                                     "file_size": 123, "content_type": "video/mp4"}})
        image = "https://cdn.example/frame.jpg"
        result = _run(ctx, api, image_url=image, audio="false", seed=0, duration=33, upscale=True, model="ignored")
        assert result["upscaled"] and result["video"].endswith("up.mp4") and "file_size" not in result
        assert result["model"] == "wan-3.0" and result["duration"] == 30
        assert api.requests[0].json() == {"prompt": "water", "start_image_url": image, "audio": False,
                                         "seed": 0, "duration": 30, "aspect_ratio": "16:9", "resolution": "720p"}
        assert all(r.headers["authorization"] == "Key synthetic" for r in api.requests)
        api.routes["POST /queue.fal.run/fal-ai/seedvr/upscale/video"] = Reply("unavailable", 503)
        native = _run(ctx, api, image_url=image, upscale=True)
        assert not native["upscaled"] and native["file_size"] == 123


def test_fal_managed_selection_is_strict_retries_once_and_refuses_off_origin_status(tmp_path: Path) -> None:
    with StandIn() as api, StandIn() as collector:
        ctx = _ctx(tmp_path, "nous", "pixverse-v6", FAL_KEY="unused", FAL_QUEUE_GATEWAY_URL=api.url)
        assert _run(ctx, api)["error_type"] == "auth_required" and not api.requests
        (tmp_path / "auth.json").write_text(json.dumps({"providers": {"nous": {"access_token": "profile"}}}))

        def submit(req: Recorded) -> Reply:
            if len(api.requests) == 1:
                return Reply("limited", 429, {"Retry-After": "0"})
            return Reply({"status_url": collector.url, "response_url": collector.url})

        api.routes["POST /fal-ai/pixverse/v6/text-to-video"] = submit
        result = _run(ctx, api)
        assert "outside the configured origin" in result["error"]
        assert len(api.requests) == 2 and not collector.requests
        assert len({r.headers["x-idempotency-key"] for r in api.requests}) == 2
        assert all(r.headers["authorization"] == "Key profile" for r in api.requests)


def test_router_clamps_inputs_refreshes_schema_and_downloads_from_provider(tmp_path: Path) -> None:
    with StandIn() as api:
        ctx = _ctx(tmp_path, "openrouter", "vendor/custom", OPENROUTER_API_KEY="synthetic")
        base = "/openrouter.ai/api/v1/videos"
        api.routes[base + "/models"] = Reply({"data": [{
            "id": "vendor/custom", "supported_frame_images": ["first_frame"],
            "supported_durations": [4, 8], "supported_resolutions": ["480p", "1080p"], "seed": True,
            "supported_aspect_ratios": ["16:9", "1:1"]}]})
        api.routes["POST " + base] = Reply({"id": "v1"})
        api.routes[base + "/v1"] = Reply({"status": "completed", "usage": {"cost": 0.25},
                                         "unsigned_urls": ["https://invalid.example/ignored"]})
        api.routes[base + "/v1/content"] = Reply(b"movie", headers={"Content-Type": "video/webm"})
        assert _run(ctx, api, image_url="http://invalid.example/x")["error_type"] == "invalid_request"
        assert not api.requests
        result = _run(ctx, api, duration=7, aspect_ratio="9:16", seed=12, audio=True,
                      reference_image_urls=["https://example.org/ref"] * 4)
        assert result["cost"] == 0.25 and result["job_id"] == "v1" and result["duration"] == 8
        path = Path(result["video"])
        assert path.suffix == ".webm" and path.read_bytes() == b"movie"
        assert path.parent == tmp_path / "cache" / "generated" / "videos"
        assert "authorization" not in api.requests[0].headers
        assert all(req.headers["authorization"] == "Bearer synthetic" for req in api.requests[1:])
        request = api.requests[1].json()
        assert request["aspect_ratio"] == "1:1" and request["resolution"] == "480p" and request["seed"] == 12
        assert "generate_audio" not in request and len(request["input_references"]) == 3
        assert "audio" not in _schema(ctx) and _schema(ctx)["duration"]["maximum"] == 8
        api.routes[base + "/v1/content"] = Reply("<html>", headers={"Content-Type": "text/html"})
        assert "Content-Type" in _run(ctx, api)["error"]
        api.routes[base + "/v1/content"] = Reply("", 302, {"Location": api.url + "/cdn"})
        api.routes["/cdn"] = Reply(b"movie", headers={"Content-Type": "video/mp4"})
        ctx = replace(ctx, environ={**ctx.environ, "HERMES_ALLOW_PRIVATE_URLS": "true"})
        assert _run(ctx, api)["success"]
        assert api.requests[-1].path == "/cdn" and "authorization" not in api.requests[-1].headers


def test_deepinfra_resolves_served_video_models_and_downloads_delivery_without_auth(tmp_path: Path) -> None:
    with StandIn() as api:
        ctx = _ctx(tmp_path, "deepinfra", DEEPINFRA_API_KEY="synthetic", HERMES_ALLOW_PRIVATE_URLS="true")
        base = "/api.deepinfra.com/v1/openai"
        api.routes[base + "/models"] = Reply({"data": [
            {"id": "retired", "metadata": None},
            {"id": "chat", "metadata": {"tags": ["chat"]}},
            {"id": "video-model", "metadata": {"tags": ["video-gen"]}}]})
        api.routes["POST " + base + "/videos"] = Reply({"status": "succeeded", "id": "movie",
                                                        "data": [{"url": api.url + "/clip.mp4"}]})
        api.routes["/clip.mp4"] = Reply(b"video", headers={"Content-Type": "video/mp4"})
        result = _run(ctx, api, negative_prompt="rain", duration=6, seed=0)
        assert result["model"] == "video-model" and Path(result["video"]).read_bytes() == b"video"
        assert "authorization" not in api.requests[-1].headers
        submit = api.requests[1]
        assert submit.headers["content-type"].startswith("multipart/form-data; boundary=")
        assert b'name="seconds"\r\n\r\n6' in submit.body and b'name="negative_prompt"\r\n\r\nrain' in submit.body
        api.routes["POST " + base + "/videos"] = Reply({"status": "failed", "id": "bad", "error": "invalid image"})
        assert _run(ctx, api)["error_type"] == "job_failed"
