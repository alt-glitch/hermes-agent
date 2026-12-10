"""image_generate against `main`.

1. The schema the model is offered, for every provider and every model `main`'s model table lists
   (its FAL catalog, each plugin's catalog, the Krea and Portal ids): `main` renders it with
   `_build_dynamic_image_schema()` under each `image_gen.provider` / `image_gen.model`, this build
   through `build_surface` under the same config.
2. Generation through one recording stand-in: FAL's queue (direct and through the Nous gateway),
   the OpenAI-shaped image APIs (OpenAI, DeepInfra, Meta) and xAI. `main`'s requests for fixed vendor
   hosts are rewritten to the stand-in inside its HTTP clients; ours are moved by `Endpoints`.
   Compared: each request (method, vendor host, path, auth and content headers, JSON body) and the
   result, with generated file names (a timestamp and a random suffix) masked.
"""
from __future__ import annotations

import base64
import io
import json
import re
import subprocess
from pathlib import Path
from typing import Any

import pytest
from main_tree import launcher, requires_main, venv
from tests.integration.standin_http import Recorded, Reply, StandIn

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.tools import SurfaceContext, build_surface
from hermes.tools.media.image._tool import generate_with
from hermes.tools.net import Endpoints
from hermes.tools.types import ConversationState, ToolContext

pytestmark = [pytest.mark.platforms("linux"), requires_main]
SDKS = "/home/dev/workspaces/_refs/tmp/tools3/media/sdk"
HOSTS = ("queue.fal.run", "api.x.ai", "openrouter.ai")

RENDER = r'''
import json, os, sys, time
from pathlib import Path
home = Path(os.environ["HERMES_HOME"])
import tools.image_generation_tool as it
from tools.image_generation_catalog import FAL_MODELS
from hermes_cli.plugins import _ensure_plugins_discovered
_ensure_plugins_discovered()
from agent.image_gen_registry import get_provider
from plugins.image_gen.krea import _MODELS as KREA
out = []
PROVIDERS = [None, "fal", "nous", "openai", "openai-codex", "xai", "openrouter", "krea", "deepinfra", "meta-ai",
             "nosuch"]
for prov in PROVIDERS:
    models = [None, "zz/unknown-model", *FAL_MODELS, *KREA]
    p = get_provider(prov) if prov else None
    if p is not None:
        try:
            models += [m["id"] for m in p.list_models()]
        except Exception:
            pass
    for m in dict.fromkeys(models):
        lines = ["image_gen:"] + ([f"  provider: {prov}"] if prov else []) + ([f"  model: {m}"] if m else [])
        (home / "config.yaml").write_text("\n".join(lines) + "\n")
        time.sleep(0.005)
        out.append({"provider": prov, "model": m, "schema": it._build_dynamic_image_schema()})
print(json.dumps(out))
'''

GENERATE = r'''
import json, os, sys
from urllib.parse import urlsplit
sys.path.append(os.environ["SDKS"])
STAND, HOSTS = os.environ["STANDIN"], set(os.environ["STANDIN_HOSTS"].split(","))
def rewrite(url):
    p = urlsplit(url)
    return f"{STAND}/{p.netloc}{p.path}" + (f"?{p.query}" if p.query else "") if p.netloc in HOSTS else url
import httpx, requests.adapters
_sync, _req = httpx.HTTPTransport.handle_request, requests.adapters.HTTPAdapter.send
def sync(self, request):
    new = rewrite(str(request.url))
    if new != str(request.url):
        request.url = httpx.URL(new); request.headers["Host"] = request.url.netloc.decode()
    return _sync(self, request)
def req(self, request, **kw):
    request.url = rewrite(request.url); return _req(self, request, **kw)
httpx.HTTPTransport.handle_request, requests.adapters.HTTPAdapter.send = sync, req
import tools.fal_common as fc
fc.FAL_QUEUE_POLL_SECONDS = 0.05
import tools.image_generation_tool as it
print(json.dumps({"result": it._handle_image_generate(json.load(sys.stdin)["args"])}))
'''
COMPARED = ("authorization", "content-type", "x-idempotency-key", "openai-project")


def _png() -> str:
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (8, 8), (10, 200, 10)).save(out, format="PNG")
    return "data:image/png;base64," + base64.b64encode(out.getvalue()).decode()


def _run_main(code: str, payload: Any, home: Path, env: dict[str, str]) -> Any:
    home.mkdir(parents=True, exist_ok=True)
    full = {"PATH": "/usr/bin:/bin", "HOME": str(home.parent), "BENCH_HOME": str(home), "BENCH_CWD": str(home.parent),
            "SDKS": SDKS, **env}
    proc = subprocess.run([str(launcher()), str(venv() / "bin" / "python"), "-c", code], input=json.dumps(payload),
                          capture_output=True, text=True, env=full, timeout=600, check=False)
    assert proc.returncode == 0, proc.stderr[-3000:]
    return json.loads(proc.stdout.strip().splitlines()[-1])


def _ctx(root: Path, config: str, environ: dict[str, str]) -> ToolContext:
    root.mkdir(parents=True, exist_ok=True)
    (root / "config.yaml").write_text(config)
    env = {"HOME": str(root.parent), "HERMES_HOME": str(root), **environ}
    return ToolContext(home=Home.at(root), cwd=root.parent, environ=env, config=ConfigStore(root).load(lookup=env.get),
                       session_id="s", platform="cli", state=ConversationState())


def test_render_matches_main_across_the_model_table(tmp_path: Path) -> None:
    rows = _run_main(RENDER, {}, tmp_path / "main", {})
    mismatched = []
    for row in rows:
        lines = ["image_gen:"] + ([f"  provider: {row['provider']}"] if row["provider"] else []) + (
            [f"  model: {row['model']}"] if row["model"] else [])
        home = tmp_path / "ours"
        home.mkdir(exist_ok=True)
        (home / "config.yaml").write_text("\n".join(lines) + "\n")
        environ = {"HOME": str(tmp_path), "HERMES_HOME": str(home)}
        surface = build_surface(SurfaceContext(
            platform="cli", model="m", provider="custom", oneshot=False, environ=environ,
            config=ConfigStore(home).load(lookup=environ.get), enabled_toolsets=("image_gen",), assume_available=True))
        served = surface.served("image_generate")
        assert served is not None
        mine = {"description": served["description"], "parameters": served["parameters"]}
        if json.dumps(mine) != json.dumps(row["schema"]):
            mismatched.append((row["provider"], row["model"]))
    assert len(rows) > 200 and mismatched == []


PNG_B64 = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\0" * 32).decode()


def _fal_routes(stand: StandIn, prefix: str) -> dict[str, Any]:
    def submit(request: Recorded) -> Reply:
        app = request.path[len(prefix) + 1:]
        base = f"{stand.url}{prefix}/{app}/requests/r1"
        return Reply({"request_id": "r1", "status_url": f"{base}/status", "response_url": base,
                      "cancel_url": f"{base}/cancel"})

    def answer(request: Recorded) -> Reply:
        if request.method == "POST":
            return submit(request)
        if request.path.endswith("/status"):
            return Reply({"status": "COMPLETED", "logs": None})
        if "clarity-upscaler" in request.path:
            return Reply({"image": {"url": "https://cdn.example/up.png", "width": 2048, "height": 1536}})
        return Reply({"images": [{"url": "https://cdn.example/out.png", "width": 1024, "height": 768}]})
    return {"answer": answer}


CASES: list[dict[str, Any]] = [
    {"name": "fal-direct", "env": {"FAL_KEY": "fal-k"}, "args": {"prompt": "a fox", "aspect_ratio": "square"}},
    {"name": "fal-edit", "env": {"FAL_KEY": "fal-k"}, "args": {"prompt": "make it blue", "image_url": "{png}"}},
    {"name": "fal-upscale", "env": {"FAL_KEY": "fal-k"}, "args": {"prompt": "a fox", "upscale": True}},
    {"name": "fal-model", "env": {"FAL_KEY": "fal-k"}, "config": "image_gen:\n  model: fal-ai/flux-2-pro\n",
     "args": {"prompt": "a fox", "aspect_ratio": "portrait"}},
    {"name": "fal-text-only-refuses-source", "env": {"FAL_KEY": "fal-k"},
     "config": "image_gen:\n  model: fal-ai/z-image/turbo\n", "args": {"prompt": "x", "image_url": "{png}"}},
    {"name": "fal-managed", "env": {"TOOL_GATEWAY_USER_TOKEN": "nous-tok", "FAL_QUEUE_GATEWAY_URL": "{stand}/gw"},
     "args": {"prompt": "a fox"}},
    {"name": "no-backend", "env": {}, "args": {"prompt": "a fox"}},
    {"name": "selected-fal-no-key", "env": {}, "config": "image_gen:\n  provider: fal\n", "args": {"prompt": "a fox"}},
    {"name": "empty-prompt", "env": {"FAL_KEY": "fal-k"}, "args": {"prompt": ""}},
    {"name": "openai", "env": {"OPENAI_API_KEY": "sk-oai", "OPENAI_BASE_URL": "{stand}/oai/v1"},
     "config": "image_gen:\n  provider: openai\n  model: gpt-image-2-high\n", "args": {"prompt": "a fox"}},
    {"name": "openai-missing-key", "env": {}, "config": "image_gen:\n  provider: openai\n", "args": {"prompt": "x"}},
    {"name": "deepinfra", "env": {"DEEPINFRA_API_KEY": "di-k", "DEEPINFRA_BASE_URL": "{stand}/di/v1/openai",
                                  "DEEPINFRA_IMAGE_MODEL": "black-forest-labs/FLUX-1-schnell"},
     "config": "image_gen:\n  provider: deepinfra\n", "args": {"prompt": "a fox", "aspect_ratio": "portrait"}},
    {"name": "meta", "env": {"META_MODEL_API_KEY": "meta-k", "META_BASE_URL": "{stand}/meta/v1"},
     "config": "image_gen:\n  provider: meta-ai\n", "args": {"prompt": "a fox"}},
    {"name": "xai", "env": {"XAI_API_KEY": "xai-k"}, "config": "image_gen:\n  provider: xai\n",
     "args": {"prompt": "a fox", "aspect_ratio": "landscape"}},
    {"name": "openrouter", "env": {"OPENROUTER_API_KEY": "or-k"}, "config": "image_gen:\n  provider: openrouter\n",
     "args": {"prompt": "a fox", "aspect_ratio": "portrait"}},
    {"name": "openrouter-fallback", "env": {"OPENROUTER_API_KEY": "or-k"}, "or_first_fails": True,
     "config": "image_gen:\n  provider: openrouter\n", "args": {"prompt": "a fox"}},
    {"name": "openrouter-model", "env": {"OPENROUTER_API_KEY": "or-k"},
     "config": "image_gen:\n  provider: openrouter\n  model: google/gemini-3-pro-image\n",
     "args": {"prompt": "a fox", "image_url": "{png}"}},
    {"name": "unknown-provider", "env": {}, "config": "image_gen:\n  provider: nosuch\n", "args": {"prompt": "x"}},
]


def _fill(value: Any, stand: StandIn, png: str) -> Any:
    if isinstance(value, str):
        return value.replace("{stand}", stand.url).replace("{png}", png)
    if isinstance(value, dict):
        return {k: _fill(v, stand, png) for k, v in value.items()}
    return value


def _seen(requests: list[Recorded]) -> list[dict[str, Any]]:
    out = []
    for r in requests:
        try:
            body: Any = r.json()
        except ValueError:
            body = sorted(name.decode() for name in re.findall(rb'name="([^"]+)"', r.body))
        if isinstance(body, dict) and isinstance(body.get("storage_options"), dict):  # a timestamped name
            body["storage_options"]["filename"] = re.sub(r"\d{8}-\d{6}-[0-9a-f]{8}", "<stamp>",
                                                         body["storage_options"]["filename"])
        headers = {k: ("<uuid>" if k == "x-idempotency-key" else v) for k, v in sorted(r.headers.items())
                   if k in COMPARED}
        if "multipart/form-data" in headers.get("content-type", ""):
            headers["content-type"] = "multipart/form-data"
        out.append({"method": r.method, "path": r.path, "query": r.query, "body": body, "headers": headers})
    return out


def _mask(text: str) -> Any:
    text = re.sub(r"[^\s\"]*/cache/generated/images/([A-Za-z0-9_.-]+?)_\d{8}_\d{6}_[0-9a-f]{8}\.(\w+)",
                  r"<GEN>/\1.\2", text)
    return json.loads(text)


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_generation_matches_main(case: dict[str, Any], tmp_path: Path) -> None:
    png = _png()
    with StandIn() as stand:
        answer = _fal_routes(stand, "/queue.fal.run")["answer"]
        gateway = _fal_routes(stand, "/gw")["answer"]
        b64 = Reply({"created": 0, "data": [{"b64_json": PNG_B64}]})
        chat = Reply({"choices": [{"message": {"role": "assistant", "content": "", "images": [
            {"type": "image_url", "image_url": {"url": "data:image/png;base64," + PNG_B64}}]}}]})

        def chat_reply(r: Recorded) -> Reply:
            if case.get("or_first_fails") and r.json().get("model") == "openai/gpt-5.4-image-2":
                return Reply({"error": {"message": "No endpoints found for openai/gpt-5.4-image-2", "code": 404}}, 404)
            return chat
        stand.fallback = lambda r: (answer(r) if r.host == "queue.fal.run" else gateway(r) if r.host == "gw" else
                                    b64 if r.path.endswith(("/images/generations", "/images/edits")) else
                                    chat_reply(r) if r.path.endswith("/chat/completions") else None)
        args, env = _fill(case["args"], stand, png), _fill(case["env"], stand, png)
        theirs = _run_main(GENERATE, {"args": args}, tmp_path / "m" / "home",
                           {**env, "STANDIN": stand.url, "STANDIN_HOSTS": ",".join(HOSTS)}
                           ) if "config" not in case else None
        if theirs is None:
            home = tmp_path / "m" / "home"
            home.mkdir(parents=True)
            (home / "config.yaml").write_text(case["config"])
            theirs = _run_main(GENERATE, {"args": args}, home,
                               {**env, "STANDIN": stand.url, "STANDIN_HOSTS": ",".join(HOSTS)})
        their_requests = _seen(stand.requests)
        stand.requests.clear()
        ctx = _ctx(tmp_path / "o" / "home", case.get("config", ""), env)
        mine = generate_with(args, ctx, Endpoints(stand.rebase(f"https://{h}" for h in HOSTS)))
        my_requests = _seen(stand.requests)
    assert my_requests == their_requests
    assert _mask(mine) == _mask(theirs["result"])
