"""video_generate, xai_video_edit and xai_video_extend against `main`, with xAI's videos API played by a local
stand-in: the same arguments, credentials and `video_gen:` config on both sides. Compared: the schema
video_generate is rendered with for the configured backend and model, every request xAI receives (path,
body, bearer; the storage file name's timestamp and the idempotency key are random per call), and the result
JSON, refusals and xAI's failures included. `main`'s requests are moved to the stand-in at httpx's transport,
ours by `Endpoints`.
"""

import base64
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
from hermes.tools.media.video import video_generate_with, xai_video_edit_with, xai_video_extend_with
from hermes.tools.net import Endpoints
from hermes.tools.registry.types import ConversationState, SurfaceContext, ToolContext
from hermes.tools.specs import RenderContext, family_schemas
from hermes.tools.specs.media import render_video_generate

pytestmark = [pytest.mark.platforms("linux"), requires_main]

ORIGIN = "https://api.x.ai"
DRIVER = r"""
import json, os, sys
STAND = os.environ["STANDIN"]
import httpx
_async = httpx.AsyncHTTPTransport.handle_async_request
async def asyn(self, request):
    url = str(request.url)
    if url.startswith("https://api.x.ai"):
        request.url = httpx.URL(url.replace("https://api.x.ai", STAND + "/api.x.ai"))
        request.headers["Host"] = request.url.netloc.decode()
    return await _async(self, request)
httpx.AsyncHTTPTransport.handle_async_request = asyn
case = json.load(sys.stdin)
from tools import video_generation_tool as tool
from plugins.video_gen import xai
if case["tool"] == "schema":
    out = json.dumps({"name": "video_generate", **tool._build_dynamic_video_schema()})
elif case["tool"] == "video_generate":
    out = tool._handle_video_generate(case["args"])
elif case["tool"] == "xai_video_edit":
    out = xai._handle_xai_video_edit(case["args"])
else:
    out = xai._handle_xai_video_extend(case["args"])
print(json.dumps({"result": out}))
"""
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8DwHwAFBQIAX8jx0gAAAABJRU5E"
                       "rkJggg==")
KEY = {"XAI_API_KEY": "xai-key"}
XAI = "video_gen:\n  provider: xai\n"
DONE = {"status": "done", "model": "grok-imagine-video", "video": {
    "url": "https://vidgen.x.ai/tmp/v.mp4", "duration": 8,
    "file_output": {"public_url": "https://files-cdn.x.ai/v.mp4", "filename": "v.mp4", "expires_at": None}},
    "usage": {"cost_in_usd_ticks": 5}}

CASES: dict[str, dict[str, Any]] = {
    "schema-none": {"tool": "schema", "env": {}},
    "schema-xai-auto": {"tool": "schema", "env": KEY},
    "schema-xai-15": {"tool": "schema", "env": KEY, "config": XAI + "  model: grok-imagine-video-1.5\n"},
    "schema-no-storage": {"tool": "schema", "env": KEY,
                          "config": XAI + "  xai:\n    storage:\n      enabled: false\n"},
    "schema-fal-configured": {"tool": "schema", "env": {"FAL_KEY": "k"}, "config": "video_gen:\n  provider: nope\n"},
    "text": {"tool": "video_generate", "env": KEY, "args": {"prompt": " a red ball bouncing ", "duration": 30,
                                                             "aspect_ratio": "21:9", "resolution": "1080P"}},
    "image-url": {"tool": "video_generate", "env": KEY, "config": XAI,
                  "args": {"prompt": "animate", "image_url": "https://example.com/a.png", "seed": 3}},
    "local-image": {"tool": "video_generate", "env": KEY, "args": {"prompt": "animate", "image_url": "{files}/a.png"}},
    "missing-image": {"tool": "video_generate", "env": KEY,
                      "args": {"prompt": "p", "image_url": "{files}/no.png"}},
    "references": {"tool": "video_generate", "env": KEY, "config": XAI + "  model: grok-imagine-video-1.5\n",
                   "args": {"prompt": "p", "duration": "12", "reference_image_urls": "https://example.com/r.png"}},
    "too-many-refs": {"tool": "video_generate", "env": KEY,
                      "args": {"prompt": "p", "reference_image_urls": [f"https://e.com/{i}.png" for i in range(8)]}},
    "image-and-refs": {"tool": "video_generate", "env": KEY, "args": {
        "prompt": "p", "image_url": "https://e.com/a.png", "reference_image_urls": ["https://e.com/b.png"]}},
    "ftp-image": {"tool": "video_generate", "env": KEY, "args": {"prompt": "p", "image_url": "ftp://e.com/a.png"}},
    "no-prompt": {"tool": "video_generate", "env": KEY, "args": {"prompt": "  "}},
    "edit-args": {"tool": "video_generate", "env": KEY, "args": {"prompt": "p", "video_url": "https://e.com/v.mp4"}},
    "no-backend": {"tool": "video_generate", "env": {}, "args": {"prompt": "p"}},
    "unknown-backend": {"tool": "video_generate", "env": KEY, "config": "video_gen:\n  provider: nope\n",
                        "args": {"prompt": "p"}},
    "no-credentials": {"tool": "video_generate", "env": {}, "config": XAI, "args": {"prompt": "p"}},
    "configured-model": {"tool": "video_generate", "env": KEY, "config": XAI + "  model: grok-imagine-video-2\n",
                         "args": {"prompt": "p"}},
    "no-storage": {"tool": "video_generate", "env": KEY,
                   "poll": {**DONE, "video": {"url": "https://vidgen.x.ai/t.mp4"}},
                   "config": XAI + "  xai:\n    storage:\n      enabled: false\n", "args": {"prompt": "p"}},
    "submit-400": {"tool": "video_generate", "env": KEY, "submit": (400, {"code": "bad", "error": "nope"}),
                   "args": {"prompt": "p"}},
    "no-request-id": {"tool": "video_generate", "env": KEY, "submit": (200, {"id": "x"}), "args": {"prompt": "p"}},
    "poll-failed": {"tool": "video_generate", "env": KEY,
                    "poll": {"status": "failed", "error": {"message": "moderated"}},
                    "args": {"prompt": "p"}},
    "poll-expired": {"tool": "video_generate", "env": KEY, "poll": {"status": "EXPIRED"}, "args": {"prompt": "p"}},
    "poll-404": {"tool": "video_generate", "env": KEY, "poll_status": 404, "args": {"prompt": "p"}},
    "no-video-url": {"tool": "video_generate", "env": KEY, "poll": {"status": "done", "video": {}},
                     "args": {"prompt": "p"}},
    "edit": {"tool": "xai_video_edit", "env": KEY, "config": XAI,
             "args": {"prompt": " make it night ", "video_url": "https://files-cdn.x.ai/v.mp4"}},
    "edit-unconfigured": {"tool": "xai_video_edit", "env": KEY,
                          "args": {"prompt": "p", "video_url": "https://files-cdn.x.ai/v.mp4"}},
    "edit-local-path": {"tool": "xai_video_edit", "env": KEY, "config": XAI, "args": {"prompt": "p",
                                                                                      "video_url": "/tmp/v.mp4"}},
    "edit-no-prompt": {"tool": "xai_video_edit", "env": KEY, "config": XAI, "args": {"video_url": "https://e/v.mp4"}},
    "extend": {"tool": "xai_video_extend", "env": KEY, "config": XAI,
               "args": {"prompt": "go on", "video_url": "https://files-cdn.x.ai/v.mp4", "duration": 30}},
    "extend-bool-duration": {"tool": "xai_video_extend", "env": KEY, "config": XAI,
                             "args": {"prompt": "go on", "video_url": "https://e.com/v.mp4", "duration": True}},
    "extend-no-credentials": {"tool": "xai_video_extend", "env": {}, "config": XAI,
                              "args": {"prompt": "go on", "video_url": "https://e.com/v.mp4"}},
}


def _fill(value: Any, files: Path) -> Any:
    return json.loads(json.dumps(value).replace("{files}", str(files)))


def _main(case: dict[str, Any], stand: StandIn, root: Path) -> str:
    home = root / "main-home"
    home.mkdir(parents=True)
    (home / "config.yaml").write_text(case.get("config", ""))
    env = {"PATH": "/usr/bin:/bin", "HOME": str(root), "BENCH_HOME": str(home), "BENCH_CWD": str(root),
           "STANDIN": stand.url, **case["env"]}
    proc = subprocess.run([str(launcher()), str(venv() / "bin" / "python"), "-c", DRIVER], input=json.dumps(case),
                          capture_output=True, text=True, env=env, timeout=300, check=False)
    assert proc.returncode == 0, proc.stderr[-3000:]
    return json.loads(proc.stdout.strip().splitlines()[-1])["result"]


def _ours(case: dict[str, Any], stand: StandIn, root: Path) -> str:
    path = root / "our-home"
    path.mkdir(parents=True)
    (path / "config.yaml").write_text(case.get("config", ""))
    environ = {"HOME": str(root), "HERMES_HOME": str(path), "PATH": "/usr/bin:/bin", **case["env"]}
    config = ConfigStore(path).load(lookup=environ.get)
    if case["tool"] == "schema":
        surface = SurfaceContext(platform="cli", model="m", provider="", oneshot=False, config=config, environ=environ)
        return json.dumps(render_video_generate(family_schemas("media")["video_generate"],
                                                RenderContext(surface, frozenset())))
    ctx = ToolContext(home=Home.at(path), cwd=root, environ=environ, config=config, session_id="s", platform="cli",
                      state=ConversationState())
    run = {"video_generate": video_generate_with, "xai_video_edit": xai_video_edit_with,
           "xai_video_extend": xai_video_extend_with}[case["tool"]]
    return run(case["args"], ctx, Endpoints(stand.rebase([ORIGIN])))


def _seen(requests: list[Recorded]) -> list[dict[str, Any]]:
    out = []
    for r in requests:
        body = r.json()
        if isinstance(body, dict) and isinstance(body.get("storage_options"), dict):
            options = body["storage_options"]
            options["filename"] = re.sub(r"\d{8}-\d{6}-[0-9a-f]{8}", "<stamp>", options["filename"])
        out.append({"method": r.method, "path": r.path, "body": body, "auth": r.headers.get("authorization"),
                    "idempotent": "x-idempotency-key" in r.headers,
                    "agent": r.headers.get("user-agent", "").split("/")[0]})
    return out


@pytest.mark.parametrize("name", list(CASES))
def test_video_generation_matches_main(name: str, tmp_path: Path) -> None:
    files = tmp_path / "files"
    files.mkdir()
    (files / "a.png").write_bytes(PNG)
    case = _fill(CASES[name], files)
    with StandIn() as stand:
        status, submitted = case.get("submit", (200, {"request_id": "req-1"}))
        stand.routes["POST /api.x.ai/v1/videos/generations"] = Reply(submitted, status)
        stand.routes["POST /api.x.ai/v1/videos/edits"] = Reply(submitted, status)
        stand.routes["POST /api.x.ai/v1/videos/extensions"] = Reply(submitted, status)
        stand.routes["GET /api.x.ai/v1/videos/req-1"] = Reply(case.get("poll", DONE), case.get("poll_status", 200))
        theirs = _main(case, stand, tmp_path / "m")
        their_requests = _seen(stand.requests)
        stand.requests.clear()
        mine = _ours(case, stand, tmp_path / "o")
        my_requests = _seen(stand.requests)
    assert my_requests == their_requests
    if case["tool"] == "schema":
        assert json.dumps(json.loads(mine)) == json.dumps(json.loads(theirs))   # key order is what the model reads
    else:
        assert json.loads(mine) == json.loads(theirs)
        assert "xai-key" not in mine
