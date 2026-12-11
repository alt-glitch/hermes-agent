"""image_generate through the surface and dispatch, against local stand-ins: the schema offered
follows `image_gen.model` (a text-only model loses the edit arguments), an edit sends a local source
inline after vision's read rules, a sandboxed backend refuses a host path outside the media caches
before anything is sent; Krea submits, polls and caches its result (and gives up at its deadline, or
at once when the turn is interrupted); the Codex backend is reached with the login's token, host and
workspace headers."""

import base64
import io
import json
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from tests.differential.test_tools_image_vs_main import FakeClock, _fal_routes, codex_login, codex_routes, krea_routes
from tests.integration.standin_http import Recorded, StandIn

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.model import Cancelled, ToolCall
from hermes.tools import SurfaceContext
from hermes.tools.media.image.handler import generate_with
from hermes.tools.net import Endpoints
from hermes.tools.registry.dispatch import run as run_tool
from hermes.tools.registry.surface import build as build_surface
from hermes.tools.registry.types import ConversationState, ToolContext


def _ctx(root: Path, config: str, assume: bool = False, **env: str) -> tuple[ToolContext, Any]:
    home = root / ".hermes"
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.yaml").write_text(config)
    environ = {"HOME": str(root), "HERMES_HOME": str(home), "FAL_KEY": "fal-test", **env}
    cfg = ConfigStore(home).load(lookup=environ.get)
    surface = build_surface(SurfaceContext(platform="cli", model="m", provider="custom", oneshot=False, config=cfg,
                                           environ=environ, enabled_toolsets=("image_gen",), assume_available=assume))
    ctx = ToolContext(home=Home.at(home), cwd=root, environ=environ, config=cfg, session_id="s", platform="cli",
                      state=ConversationState())
    return ctx, surface


def test_the_offered_schema_follows_the_configured_model(tmp_path: Path) -> None:
    _, edit = _ctx(tmp_path / "a", "")
    _, text_only = _ctx(tmp_path / "b", "image_gen:\n  model: fal-ai/z-image/turbo\n")
    _, styled = _ctx(tmp_path / "c", "image_gen:\n  provider: krea\n", assume=True)
    assert set(edit.served("image_generate")["parameters"]["properties"]) == {
        "prompt", "aspect_ratio", "image_url", "reference_image_urls", "upscale"}
    assert set(text_only.served("image_generate")["parameters"]["properties"]) == {"prompt", "aspect_ratio", "upscale"}
    assert text_only.served("image_generate")["description"].startswith("Generate images from text")
    krea = styled.served("image_generate")["parameters"]["properties"]
    assert {"creativity", "intensity", "complexity", "movement"} <= set(krea)
    assert krea["reference_image_urls"]["maxItems"] == 10


def test_an_edit_sends_its_local_source_inline(tmp_path: Path) -> None:
    from PIL import Image

    source = tmp_path / "cat.png"
    Image.new("RGB", (16, 16), (1, 2, 3)).save(source)
    with StandIn() as stand:
        stand.fallback = _fal_routes(stand, "/queue.fal.run")["answer"]
        ctx, _ = _ctx(tmp_path, "")
        out = generate_with({"prompt": "make it blue", "image_url": str(source)}, ctx,
                            Endpoints(stand.rebase(["https://queue.fal.run"])))
    submitted = stand.requests[0]
    assert submitted.path == "/queue.fal.run/fal-ai/flux-2/klein/9b/edit"
    assert submitted.headers["authorization"] == "Key fal-test"
    assert submitted.json()["image_urls"][0].startswith("data:image/png;base64,")
    assert json.loads(out) == {"success": True, "image": "https://cdn.example/out.png", "modality": "image",
                               "upscaled": False}


def test_a_sandboxed_backend_refuses_a_host_path_before_sending(tmp_path: Path) -> None:
    secret = tmp_path / "private.png"
    secret.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\0" * 16)
    with StandIn() as stand:
        stand.fallback = _fal_routes(stand, "/queue.fal.run")["answer"]
        ctx, surface = _ctx(tmp_path, "terminal:\n  backend: docker\n")
        call = ToolCall("c", "tool_call", json.dumps({"calls": [{"name": "image_generate", "arguments": {
            "prompt": "x", "image_url": str(secret)}}]}))
        out = run_tool(call, surface, ctx).content
    assert "is not reachable inside the sandbox" in out and stand.requests == []


def _png(size: tuple[int, int] = (16, 12)) -> bytes:
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", size, (200, 20, 20)).save(out, format="PNG")
    return out.getvalue()


KREA = "image_gen:\n  provider: krea\nsecurity:\n  allow_private_urls: true\n"


def test_krea_submits_polls_and_caches_the_result(tmp_path: Path) -> None:
    png = _png()
    with StandIn() as stand:
        stand.fallback = krea_routes(stand, {}, png)
        ctx, _ = _ctx(tmp_path, KREA.replace("provider: krea", "provider: krea\n  model: krea-3"), KREA_API_KEY="k")
        out = json.loads(generate_with({"prompt": "a red box", "aspect_ratio": "portrait", "thinking": "high",
                                        "creativity": "high"}, ctx,
                                       Endpoints(stand.rebase(["https://api.krea.ai"])), FakeClock()))
    submit, *polls, download = stand.requests
    assert submit.path == "/api.krea.ai/generate/image/krea/krea-3"
    assert submit.json() == {"prompt": "a red box", "resolution": "1K", "thinking_mode": "high", "aspect_ratio": "9:16"}
    assert [p.path for p in polls] == ["/api.krea.ai/jobs/job-1"] * 2 and download.path == "/cdn/out.png"
    assert out["success"] and out["model"] == "krea-3" and out["thinking_mode"] == "high" and "creativity" not in out
    saved = Path(out["image"])
    assert saved.parent == ctx.home.path / "cache" / "generated" / "images" and saved.name.startswith("krea_krea-3_")
    assert saved.read_bytes() == png


def test_krea_gives_up_at_its_deadline(tmp_path: Path) -> None:
    with StandIn() as stand:
        stand.fallback = krea_routes(stand, {"never": True}, b"")
        ctx, _ = _ctx(tmp_path, KREA, KREA_API_KEY="k")
        clock = FakeClock()
        out = json.loads(generate_with({"prompt": "x"}, ctx, Endpoints(stand.rebase(["https://api.krea.ai"])), clock))
    assert out["error"] == "Krea job job-1 did not complete within 180s (last status: processing)"
    assert out["error_type"] == "timeout" and 180 <= clock.t < 186
    assert len(stand.requests) == 1 + 38    # 2 s backing off by 1.3x to a 5 s ceiling


def test_an_interrupt_stops_a_krea_poll_at_once(tmp_path: Path) -> None:
    with StandIn() as stand:
        stand.fallback = krea_routes(stand, {"never": True}, b"")
        ctx, _ = _ctx(tmp_path, KREA, KREA_API_KEY="k")
        threading.Timer(0.3, ctx.cancel.set).start()
        started = time.monotonic()
        with pytest.raises(Cancelled):
            generate_with({"prompt": "x"}, ctx, Endpoints(stand.rebase(["https://api.krea.ai"])))
    assert time.monotonic() - started < 1.5 and [r.method for r in stand.requests] == ["POST"]


def test_krea_refuses_local_references_before_sending(tmp_path: Path) -> None:
    big = tmp_path / "big.png"
    big.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\0" * (3 * 1024 * 1024))
    with StandIn() as stand:
        ctx, _ = _ctx(tmp_path, KREA, KREA_API_KEY="k")
        (ctx.home.path / "auth.json").write_text("{}")
        endpoints = Endpoints(stand.rebase(["https://api.krea.ai"]))
        too_big = json.loads(generate_with({"prompt": "x", "image_url": str(big)}, ctx, endpoints, FakeClock()))
        secret = json.loads(generate_with({"prompt": "x", "image_url": str(ctx.home.path / "auth.json")}, ctx,
                                          endpoints, FakeClock()))
    assert too_big["error_type"] == "source_too_large" and "over 3 MB" in too_big["error"]
    assert secret["error_type"] == "invalid_image_url" and "credential store" in secret["error"]
    assert stand.requests == []


def test_codex_generates_with_the_login(tmp_path: Path) -> None:
    png = _png((24, 10))
    with StandIn() as stand:
        stand.fallback = codex_routes({}, png)
        ctx, _ = _ctx(tmp_path, "image_gen:\n  provider: openai-codex\n  model: gpt-image-2-low\n",
                      HERMES_CODEX_BASE_URL=f"{stand.url}/codex")
        codex_login(ctx.home.path)
        out = json.loads(generate_with({"prompt": "a fox", "aspect_ratio": "square"}, ctx))
    (sent,) = stand.requests
    assert sent.path == "/codex/images/generations"
    assert sent.json() == {"prompt": "a fox", "model": "gpt-image-2", "n": 1, "quality": "low", "size": "1024x1024",
                           "background": "opaque"}
    assert sent.headers["chatgpt-account-id"] == "acct-123" and sent.headers["originator"] == "codex_cli_rs"
    assert sent.headers["authorization"].startswith("Bearer ey") and sent.headers["x-codex-image-turn-id"]
    assert out["pixel_size"] == "24x10" and out["imagegen_request_id"] == "igr-42" and out["model"] == "gpt-image-2-low"
    saved = Path(out["image"])
    assert saved.read_bytes() == png and saved.name.startswith("openai_codex_gpt-image-2-low_")


def test_codex_sends_sources_inline_and_refuses_an_expired_login(tmp_path: Path) -> None:
    source = tmp_path / "in.webp"
    source.write_bytes(_png())
    with StandIn() as stand:
        stand.fallback = codex_routes({}, _png())
        ctx, _ = _ctx(tmp_path, "image_gen:\n  provider: openai-codex\n", HERMES_CODEX_BASE_URL=f"{stand.url}/codex")
        codex_login(ctx.home.path)
        edited = json.loads(generate_with({"prompt": "blue", "image_url": str(source)}, ctx))
        codex_login(ctx.home.path, expires_in=-60)
        expired = json.loads(generate_with({"prompt": "blue"}, ctx))
    sent: Recorded = stand.requests[0]
    assert sent.path == "/codex/images/edits" and len(stand.requests) == 1
    url = sent.json()["images"][0]["image_url"]
    assert url.startswith("data:image/png;base64,") and base64.b64decode(url.split(",", 1)[1]) == source.read_bytes()
    assert edited["modality"] == "image" and edited["input_image_count"] == 1
    assert expired["error_type"] == "auth_required" and "hermes auth add openai-codex" in expired["error"]
