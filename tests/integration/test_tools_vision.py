"""vision_analyze through dispatch against a local OpenAI-compatible stand-in for the auxiliary vision
model: an image over the 20 MB payload ceiling arrives downscaled with the coordinate note, the
path confinement under a sandboxed terminal backend, and Pillow absent (the provisioner says the
`vision` extra is not installed) failing a region crop with `main`'s words."""

import io
import json
import os
from pathlib import Path
from typing import Any

from tests.differential.test_tools_vision_vs_main import Pillow, _model
from tests.integration.standin_http import StandIn

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.model import ToolCall
from hermes.tools import NoProvisioner, Provisioner, SurfaceContext
from hermes.tools.registry.dispatch import run as run_tool
from hermes.tools.registry.surface import build as build_surface
from hermes.tools.registry.types import ConversationState, ToolContext


def _ctx(root: Path, stand: StandIn, packages: Provisioner, extra: str = "") -> tuple[ToolContext, Any]:
    home = root / ".hermes"
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.yaml").write_text(
        f"model:\n  provider: custom\n  default: m\n  base_url: {stand.url}/v1\n  api_key: k\n"
        f"auxiliary:\n  vision:\n    provider: custom\n    model: vis\n    base_url: {stand.url}/v1\n    api_key: kv\n"
        + extra)
    environ = {"HOME": str(root), "HERMES_HOME": str(home), "PATH": os.environ.get("PATH", "/usr/bin:/bin")}
    cfg = ConfigStore(home).load(lookup=environ.get)
    surface = build_surface(SurfaceContext(platform="cli", model="m", provider="custom", oneshot=False, config=cfg,
                                           environ=environ, enabled_toolsets=("vision",), assume_available=True))
    ctx = ToolContext(home=Home.at(home), cwd=root, environ=environ, config=cfg, session_id="s", platform="cli",
                      state=ConversationState(), packages=packages)
    return ctx, surface


def _call(ctx: ToolContext, surface: Any, args: dict[str, Any]) -> dict[str, Any]:
    return json.loads(run_tool(ToolCall("c", "vision_analyze", json.dumps(args)), surface, ctx).content)


def test_an_image_over_the_ceiling_is_downscaled_and_says_so(tmp_path: Path) -> None:
    from PIL import Image

    big = tmp_path / "noise.png"
    Image.frombytes("RGB", (3000, 2400), os.urandom(3000 * 2400 * 3)).save(big, format="PNG", compress_level=0)
    with StandIn({"/v1/chat/completions": _model("Static.")}) as stand:
        ctx, surface = _ctx(tmp_path, stand, Pillow())
        result = _call(ctx, surface, {"image_url": str(big), "question": "What is it?"})
    url = stand.requests[0].json()["messages"][0]["content"][1]["image_url"]["url"]
    assert len(url) <= 5 * 1024 * 1024 and url.startswith("data:image/png;base64,")
    sent = Image.open(io.BytesIO(__import__("base64").b64decode(url.split(",", 1)[1])))
    assert result["success"] is True and result["scale_note"].startswith(f"Image downscaled from 3000x2400 to "
                                                                         f"{sent.width}x{sent.height}")
    assert result["analysis"] == f"[{result['scale_note']}] Static."


def test_a_sandboxed_backend_reads_only_the_media_caches(tmp_path: Path) -> None:
    from PIL import Image

    outside = tmp_path / "photo.png"
    Image.new("RGB", (8, 8)).save(outside)
    with StandIn({"/v1/chat/completions": _model("Black.")}) as stand:
        ctx, surface = _ctx(tmp_path, stand, Pillow(), "terminal:\n  backend: docker\n")
        cached = ctx.home.path / "cache" / "images" / "photo.png"
        cached.parent.mkdir(parents=True)
        cached.write_bytes(outside.read_bytes())
        refused = _call(ctx, surface, {"image_url": str(outside), "question": "q"})
        allowed = _call(ctx, surface, {"image_url": str(cached), "question": "q"})
    assert "is not reachable inside the sandbox" in refused["error"]
    assert allowed == {"success": True, "analysis": "Black."}
    assert len(stand.requests) == 1


def test_without_pillow_a_region_crop_names_the_fix(tmp_path: Path) -> None:
    from PIL import Image

    png = tmp_path / "a.png"
    Image.new("RGB", (8, 8)).save(png)
    with StandIn({"/v1/chat/completions": _model("x")}) as stand:
        ctx, surface = _ctx(tmp_path, stand, NoProvisioner())
        result = _call(ctx, surface, {"image_url": str(png), "question": "q", "region": [0, 0, 4, 4]})
    assert result["success"] is False and stand.requests == []
    assert result["error"] == ("Error analyzing image: region cropping requires Pillow (run `hermes pm repair`); "
                               "retry without the region parameter.")
