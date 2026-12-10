"""image_generate through the surface and dispatch, against a local stand-in for FAL's queue: the
schema offered follows `image_gen.model` (a text-only model loses the edit arguments), an edit sends
a local source inline after vision's read rules, and a sandboxed backend refuses a host path outside
the media caches before anything is sent."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from tests.differential.test_tools_image_vs_main import _fal_routes
from tests.integration.standin_http import StandIn

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.model import ToolCall
from hermes.tools import SurfaceContext, build_surface, run_tool
from hermes.tools.media.image._tool import generate_with
from hermes.tools.net import Endpoints
from hermes.tools.types import ConversationState, ToolContext


def _ctx(root: Path, config: str, assume: bool = False) -> tuple[ToolContext, Any]:
    home = root / ".hermes"
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.yaml").write_text(config)
    environ = {"HOME": str(root), "HERMES_HOME": str(home), "FAL_KEY": "fal-test"}
    cfg = ConfigStore(home).load(lookup=environ.get)
    surface = build_surface(SurfaceContext(platform="cli", model="m", provider="custom", oneshot=False, config=cfg,
                                           environ=environ, enabled_toolsets=("image_gen",), assume_available=assume))
    ctx = ToolContext(home=Home.at(home), cwd=root, environ=environ, config=cfg, session_id="s", platform="cli",
                      state=ConversationState())
    return ctx, surface


def test_the_offered_schema_follows_the_configured_model(tmp_path: Path) -> None:
    _, edit = _ctx(tmp_path / "a", "")
    _, text_only = _ctx(tmp_path / "b", "image_gen:\n  model: fal-ai/z-image/turbo\n")
    _, styled = _ctx(tmp_path / "c", "image_gen:\n  provider: krea\n", assume=True)  # rendered, not served here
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
