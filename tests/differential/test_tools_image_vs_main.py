"""image_generate against `main`.

1. The schema the model is offered, for every provider and every model `main`'s model table lists
   (its FAL catalog, each plugin's catalog, the Krea and Portal ids): `main` renders it with
   `_build_dynamic_image_schema()` under each `image_gen.provider` / `image_gen.model`, this build
   through `build_surface` under the same config.
2. Generation through one recording stand-in: FAL's queue (direct and through the Nous gateway),
   the OpenAI-shaped image APIs (OpenAI, DeepInfra, Meta), xAI, Krea (submit, poll, Enhance, the
   result download) and the Codex backend's images endpoints (`HERMES_CODEX_BASE_URL` points both
   at the stand-in; the login is an `auth.json` written into both homes). `main`'s requests for
   fixed vendor hosts are rewritten to the stand-in inside its HTTP clients; ours are moved by
   `Endpoints`. Krea's poll clock is a fake on both sides (`main`: `time.sleep` advances
   `time.monotonic`), so its 180 s deadline runs in milliseconds. Compared: each request (method,
   vendor host, path, auth and content headers plus each case's own, JSON body), the result with
   generated file names (a timestamp and a random suffix) masked, and the files saved on disk.
"""

import base64
import hashlib
import io
import json
import os
import re
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest
from main_tree import launcher, requires_main, venv
from tests.integration.standin_http import Recorded, Reply, StandIn

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.tools import SurfaceContext, build_surface
from hermes.tools.media.image.handler import generate_with
from hermes.tools.net import Endpoints
from hermes.tools.registry.types import ConversationState, ToolContext

pytestmark = [pytest.mark.platforms("linux"), requires_main]
SDKS = os.environ.get("HERMES_WEB_SDKS", "/home/dev/workspaces/_refs/tmp/tools3/media/sdk")
# The cases where `main` calls fal_client from SDKS (without it, `main` makes no request at all).
NEEDS_SDKS = frozenset({"fal-direct", "fal-edit", "fal-upscale", "fal-model", "managed-krea-own-key-goes-to-fal",
                        "managed-krea-busy-falls-back"})
HOSTS = ("queue.fal.run", "api.x.ai", "openrouter.ai", "api.krea.ai")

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
if os.environ.get("FAKE_CLOCK"):
    import time as _time
    _real, _offset = _time.monotonic, [0.0]
    _time.sleep = lambda s: _offset.__setitem__(0, _offset[0] + s)
    _time.monotonic = lambda: _real() + _offset[0]
if os.environ.get("ENTITLED"):  # the Portal's entitlement answer, which is a network call
    import tools.managed_tool_gateway as mtg
    mtg.managed_nous_tools_enabled = lambda **kw: True
import tools.fal_common as fc
fc.FAL_QUEUE_POLL_SECONDS = 0.05
import tools.image_generation_tool as it
print(json.dumps({"result": it._handle_image_generate(json.load(sys.stdin)["args"])}))
'''
COMPARED = ("authorization", "content-type", "x-idempotency-key", "openai-project")
MASKED = ("x-idempotency-key", "x-codex-image-turn-id")
OWN_HEADERS = ("api.krea.ai", "kgw", "codex")    # hosts whose User-Agent and identity headers are the vendor contract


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
PRIVATE = "security:\n  allow_private_urls: true\n"   # last in a config: the stand-in's downloads are on loopback
CODEX_HEADERS = ("user-agent", "originator", "chatgpt-account-id", "x-openai-internal-codex-residency",
                 "x-codex-image-turn-id")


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


def _under(config: str, env: dict[str, str], extra: dict[str, Any], cases: list[dict[str, Any]]
           ) -> list[dict[str, Any]]:
    """One provider's cases: its config first, its environment beneath each case's own."""
    return [{**extra, **c, "env": {**env, **c.get("env", {})}, "config": config + c.get("config", "")}
            for c in cases]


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
    *_under("image_gen:\n  provider: krea\n", {"KREA_API_KEY": "krea-k"}, {"compare": ("user-agent",)}, [
        {"name": "krea-default-cached", "config": PRIVATE, "args": {"prompt": "a fox"}},
        {"name": "krea-bare-url", "args": {"prompt": "a fox", "aspect_ratio": "portrait"}},
        {"name": "krea-2-large-controls", "config": "  model: krea-2-large\n" + PRIVATE,
         "args": {"prompt": "a fox", "aspect_ratio": "square", "creativity": "HIGH", "intensity": 40,
                  "complexity": 101, "movement": True, "thinking": "high", "resolution": "2K"}},
        {"name": "krea-turbo-env", "env": {"KREA_IMAGE_MODEL": "krea-2-medium-turbo"},
         "config": "  krea:\n    creativity: raw\n", "args": {"prompt": "a fox"}},
        {"name": "krea-model-precedence", "env": {"KREA_IMAGE_MODEL": "krea-2-medium-turbo"},
         "config": "  model: krea-2-large\n  krea:\n    model: krea-3\n", "args": {"prompt": "a fox"}},
        {"name": "krea-3-generate", "config": "  krea:\n    model: krea-3\n" + PRIVATE,
         "args": {"prompt": "a fox", "thinking": "high", "resolution": "2k", "creativity": "low", "intensity": 5}},
        {"name": "krea-3-edit", "config": "  model: krea-3\n" + PRIVATE,
         "args": {"prompt": "make it blue", "image_url": "{png}", "aspect_ratio": "square",
                  "reference_image_urls": ["https://example.com/a.png", "{file}", "{png}", "https://e.com/b.png",
                                           "https://e.com/c.png"]}},
        {"name": "krea-2-style-refs", "config": PRIVATE,
         "args": {"prompt": "a fox", "image_url": "{file}", "reference_image_urls": "https://example.com/a.png"}},
        {"name": "krea-missing-file", "args": {"prompt": "a fox", "image_url": "/nonexistent/ref.png"}},
        {"name": "krea-upscale", "config": PRIVATE, "args": {"prompt": "a fox", "upscale": True}},
        {"name": "krea-upscale-config", "config": "  krea:\n    upscale: true\n", "args": {"prompt": "a fox"},
         "krea": {"enhance_fails": True}},
        {"name": "krea-missing-key", "env": {"KREA_API_KEY": ""}, "args": {"prompt": "a fox"}},
        {"name": "krea-blank-prompt", "args": {"prompt": "   "}},
        {"name": "krea-vendor-error", "args": {"prompt": "a fox"},
         "krea": {"submit": (422, {"detail": [{"loc": ["aspect_ratio"], "msg": "bad"}]})}},
        {"name": "krea-vendor-error-message", "args": {"prompt": "a fox"},
         "krea": {"submit": (401, {"error": {"message": "Invalid API token"}})}},
        {"name": "krea-rate-limited", "args": {"prompt": "a fox"}, "krea": {"submit": (429, "slow down")}},
        {"name": "krea-no-job-id", "args": {"prompt": "a fox"}, "krea": {"submit": (200, {"status": "queued"})}},
        {"name": "krea-job-failed", "args": {"prompt": "a fox"},
         "krea": {"job": {"status": "failed", "result": {"error": "NSFW content detected"}}}},
        {"name": "krea-job-cancelled", "args": {"prompt": "a fox"}, "krea": {"job": {"status": "cancelled"}}},
        {"name": "krea-no-url", "args": {"prompt": "a fox"}, "krea": {"job": {"status": "completed", "result": {}}}},
        {"name": "krea-poll-404", "args": {"prompt": "a fox"}, "krea": {"poll_status": 404}},
        {"name": "krea-poll-timeout", "args": {"prompt": "a fox"}, "krea": {"never": True}},
    ]),
    *_under("", {"TOOL_GATEWAY_USER_TOKEN": "nous-tok", "KREA_GATEWAY_URL": "{stand}/kgw",
                 "FAL_QUEUE_GATEWAY_URL": "{stand}/gw"},
            {"auth": "nous", "entitled": True, "compare": ("user-agent",)}, [
        {"name": "managed-krea", "config": "image_gen:\n  provider: nous\n  model: krea-2-medium\n",
         "args": {"prompt": "a fox", "creativity": "low", "upscale": True}},
        {"name": "managed-krea-3-unset-provider", "config": "image_gen:\n  model: krea-3\n",
         "args": {"prompt": "a fox", "image_url": "{png}", "thinking": "high"}},
        {"name": "managed-krea-own-key-goes-to-fal", "env": {"KREA_API_KEY": "krea-k"},
         "config": "image_gen:\n  model: krea-3\n", "args": {"prompt": "a fox"}},
        {"name": "managed-krea-rejected", "config": "image_gen:\n  provider: nous\n  model: krea-2-large\n",
         "args": {"prompt": "a fox"}, "krea": {"submit": (403, {"error": {"message": "model not priced"}})}},
        {"name": "managed-krea-busy-falls-back", "config": "image_gen:\n  provider: nous\n  model: krea-2-medium\n",
         "args": {"prompt": "a fox", "upscale": True}, "krea": {"submit": (429, {"detail": "concurrency cap"})}},
        {"name": "managed-krea-busy-no-fallback",
         "config": "image_gen:\n  provider: nous\n  model: krea-2-medium\n  krea:\n    fallback_to_fal: false\n",
         "args": {"prompt": "a fox"}, "krea": {"submit": (429, {"detail": "concurrency cap"})}},
        {"name": "managed-krea-busy-with-source", "config": "image_gen:\n  provider: nous\n  model: krea-2-medium\n",
         "args": {"prompt": "a fox", "image_url": "{png}"}, "krea": {"submit": (429, {"detail": "concurrency cap"})}},
        {"name": "krea-use-gateway", "config": "image_gen:\n  provider: krea\n  use_gateway: true\n",
         "args": {"prompt": "a fox"}},
    ]),
    *_under("image_gen:\n  provider: openai-codex\n", {"HERMES_CODEX_BASE_URL": "{stand}/codex"},
            {"auth": "codex", "compare": CODEX_HEADERS}, [
        {"name": "codex-generate", "args": {"prompt": "a fox"}},
        {"name": "codex-tier-from-model", "config": "  model: gpt-image-2-high\n",
         "args": {"prompt": "a fox", "aspect_ratio": "portrait"}},
        {"name": "codex-tier-from-env", "env": {"OPENAI_IMAGE_MODEL": "gpt-image-2-low"},
         "config": "  model: gpt-image-2-high\n  openai-codex:\n    model: gpt-image-2-high\n",
         "args": {"prompt": "a fox", "aspect_ratio": "square"}},
        {"name": "codex-scoped-tier", "config": "  model: krea-3\n  openai-codex:\n    model: gpt-image-2-low\n",
         "args": {"prompt": "a fox"}},
        {"name": "codex-edit", "config": PRIVATE,
         "args": {"prompt": "make it blue", "image_url": "{png}", "reference_image_urls": ["{file}", "{cdn}"]}},
        {"name": "codex-bad-input", "args": {"prompt": "x", "image_url": "data:text/plain;base64,aGk="}},
        {"name": "codex-not-an-image", "args": {"prompt": "x", "image_url": "data:image/png;base64,aGVsbG8="}},
        {"name": "codex-missing-file", "args": {"prompt": "x", "image_url": "/nonexistent/in.png"}},
        {"name": "codex-no-login", "auth": None, "args": {"prompt": "a fox"}},
        {"name": "codex-blank-prompt", "args": {"prompt": " \n "}},
        {"name": "codex-vendor-error", "codex": (401, {"error": {"message": "  Your session expired  "}}),
         "args": {"prompt": "a fox"}},
        {"name": "codex-vendor-error-text", "codex": (502, "upstream unavailable"), "args": {"prompt": "a fox"}},
        {"name": "codex-no-image", "codex": (200, {"data": []}), "args": {"prompt": "a fox"}},
    ]),
]


def _fill(value: Any, slots: dict[str, str]) -> Any:
    if isinstance(value, str):
        for slot, text in slots.items():
            value = value.replace(slot, text)
        return value
    if isinstance(value, dict):
        return {k: _fill(v, slots) for k, v in value.items()}
    if isinstance(value, list):
        return [_fill(v, slots) for v in value]
    return value


def _seen(requests: list[Recorded], extra: tuple[str, ...] = ()) -> list[dict[str, Any]]:
    out = []
    for r in requests:
        try:
            body: Any = r.json()
        except ValueError:
            body = sorted(name.decode() for name in re.findall(rb'name="([^"]+)"', r.body))
        if isinstance(body, dict) and isinstance(body.get("storage_options"), dict):  # a timestamped name
            body["storage_options"]["filename"] = re.sub(r"\d{8}-\d{6}-[0-9a-f]{8}", "<stamp>",
                                                         body["storage_options"]["filename"])
        names = COMPARED + (extra if r.host in OWN_HEADERS else ())  # elsewhere they are the client library's
        headers = {k: ("<uuid>" if k in MASKED else v) for k, v in sorted(r.headers.items()) if k in names}
        if "multipart/form-data" in headers.get("content-type", ""):
            headers["content-type"] = "multipart/form-data"
        out.append({"method": r.method, "path": r.path, "query": r.query, "body": body, "headers": headers})
    return out


def _mask(text: str) -> Any:
    text = re.sub(r"[^\s\"]*/cache/generated/images/([A-Za-z0-9_.-]+?)_\d{8}_\d{6}_[0-9a-f]{8}\.(\w+)",
                  r"<GEN>/\1.\2", text)
    return json.loads(text)


def _saved(home: Path) -> list[tuple[str, str]]:
    """The generated images on disk: masked name and content digest."""
    folder = home / "cache" / "generated" / "images"
    return sorted((re.sub(r"_\d{8}_\d{6}_[0-9a-f]{8}\.", ".", p.name), hashlib.sha256(p.read_bytes()).hexdigest())
                  for p in folder.iterdir()) if folder.is_dir() else []


def _jwt(claims: dict[str, Any]) -> str:
    def part(data: dict[str, Any]) -> str:
        return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()
    return f"{part({'alg': 'none'})}.{part(claims)}.sig"


def codex_login(home: Path, expires_in: float = 86400) -> None:
    """A Codex OAuth login in `auth.json` as `hermes auth add openai-codex` leaves it."""
    token = _jwt({"exp": int(time.time() + expires_in), "https://api.openai.com/auth": {
        "chatgpt_account_id": "acct-123", "chatgpt_data_residency": "us"}})
    home.mkdir(parents=True, exist_ok=True)
    (home / "auth.json").write_text(json.dumps({"version": 1, "active_provider": "openai-codex", "providers": {
        "openai-codex": {"tokens": {"access_token": token, "refresh_token": "rt-1"},
                         "last_refresh": "2026-12-01T00:00:00Z", "auth_mode": "chatgpt"}}}))


class FakeClock:
    """Krea's poll clock: a sleep moves time on at once."""

    def __init__(self) -> None:
        self.t = 0.0

    def now(self) -> float:
        return self.t

    def sleep(self, seconds: float, cancel: object) -> None:
        self.t += seconds


def krea_routes(stand: StandIn, flow: dict[str, Any], png: bytes) -> Any:
    """Krea's API (`/api.krea.ai` direct, `/kgw` the gateway) and its result CDN (`/cdn`): a job is
    `processing` on its first poll and ends on the second, as `flow` says."""
    def answer(r: Recorded) -> Reply:
        if r.host == "cdn":
            return Reply(png, headers={"Content-Type": "image/png"})
        if r.method == "POST":
            if r.path.endswith("/enhance"):
                return Reply({"job_id": "enh-1", "status": "queued"})
            status, body = flow.get("submit", (200, {"job_id": "job-1", "status": "queued"}))
            return Reply(body, status)
        job = r.path.rsplit("/", 1)[1]
        if flow.get("poll_status"):
            return Reply({"error": "Job not found"}, flow["poll_status"])
        if flow.get("never") or sum(1 for q in stand.requests if q.path == r.path) < 2:
            return Reply({"job_id": job, "status": "processing"})
        if job == "enh-1" and flow.get("enhance_fails"):
            return Reply({"job_id": job, "status": "failed", "result": {"error": "enhance failed"}})
        if job == "job-1" and flow.get("job"):
            return Reply({"job_id": job, **flow["job"]})
        return Reply({"job_id": job, "status": "completed", "completed_at": "2026-12-11T10:00:00.000Z",
                      "result": {"urls": [f"{stand.url}/cdn/{'up' if job == 'enh-1' else 'out'}.png"]}})
    return answer


def codex_routes(case: dict[str, Any], png: bytes) -> Any:
    def answer(r: Recorded) -> Reply:
        if "codex" in case:
            status, body = case["codex"]
            return Reply(body, status)
        return Reply({"created": 0, "quality": "high", "size": "1024x1024", "background": "opaque",
                      "data": [{"b64_json": base64.b64encode(png).decode()}]},
                     headers={"x-codex-imagegen-request-id": "igr-42"})
    return answer


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_generation_matches_main(case: dict[str, Any], tmp_path: Path) -> None:
    if case["name"] in NEEDS_SDKS and not os.path.isdir(SDKS):
        pytest.skip(f"main's vendor SDKs are not installed: set HERMES_WEB_SDKS (no {SDKS})")
    png = _png()
    png_bytes = base64.b64decode(png.split(",", 1)[1])
    source = tmp_path / "ref.png"
    source.write_bytes(png_bytes)
    with StandIn() as stand:
        answer = _fal_routes(stand, "/queue.fal.run")["answer"]
        gateway = _fal_routes(stand, "/gw")["answer"]
        krea = krea_routes(stand, case.get("krea", {}), png_bytes)
        codex = codex_routes(case, png_bytes)
        b64 = Reply({"created": 0, "data": [{"b64_json": PNG_B64}]})
        chat = Reply({"choices": [{"message": {"role": "assistant", "content": "", "images": [
            {"type": "image_url", "image_url": {"url": "data:image/png;base64," + PNG_B64}}]}}]})

        def chat_reply(r: Recorded) -> Reply:
            if case.get("or_first_fails") and r.json().get("model") == "openai/gpt-5.4-image-2":
                return Reply({"error": {"message": "No endpoints found for openai/gpt-5.4-image-2", "code": 404}}, 404)
            return chat
        stand.fallback = lambda r: (answer(r) if r.host == "queue.fal.run" else gateway(r) if r.host == "gw" else
                                    krea(r) if r.host in ("api.krea.ai", "kgw", "cdn") else
                                    codex(r) if r.host == "codex" else
                                    b64 if r.path.endswith(("/images/generations", "/images/edits")) else
                                    chat_reply(r) if r.path.endswith("/chat/completions") else None)
        slots = {"{stand}": stand.url, "{png}": png, "{file}": str(source), "{cdn}": f"{stand.url}/cdn/in.png"}
        args, env = _fill(case["args"], slots), _fill(case["env"], slots)
        homes = {"main": tmp_path / "m" / "home", "ours": tmp_path / "o" / "home"}
        for home in homes.values():
            home.mkdir(parents=True)
            (home / "config.yaml").write_text(case.get("config", ""))
            if case.get("auth") == "codex":
                codex_login(home)
            if case.get("auth") == "nous":
                (home / "auth.json").write_text(json.dumps({"version": 1, "providers": {"nous": {
                    "access_token": "nous-tok", "expires_at": "2099-01-01T00:00:00+00:00"}}}))
        theirs = _run_main(GENERATE, {"args": args}, homes["main"],
                           {**env, "STANDIN": stand.url, "STANDIN_HOSTS": ",".join(HOSTS), "FAKE_CLOCK": "1",
                            **({"ENTITLED": "1"} if case.get("entitled") else {})})
        their_requests = _seen(stand.requests, case.get("compare", ()))
        stand.requests.clear()
        ctx = _ctx(homes["ours"], case.get("config", ""), env)
        mine = generate_with(args, ctx, Endpoints(stand.rebase(f"https://{h}" for h in HOSTS)), FakeClock())
        my_requests = _seen(stand.requests, case.get("compare", ()))
    assert my_requests == their_requests
    assert _mask(mine) == _mask(theirs["result"])
    assert _saved(homes["ours"]) == _saved(homes["main"])
