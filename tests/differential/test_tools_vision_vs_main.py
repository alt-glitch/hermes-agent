"""vision_analyze against `main`: the same image sources, the same config (`auxiliary.vision` pointed
at a local OpenAI-compatible stand-in), the same canned model answer. Compared: what reaches the
model (the prompt text, the image part's data URL, the model name, the temperature) and the tool
result. The transport differs on purpose: `main`'s auxiliary client sends one non-streaming request,
this build's model layer streams, so `stream` and the stream options are not compared.
"""

import base64
import io
import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from main_tree import launcher, requires_main, venv
from tests.integration.standin_http import Recorded, Reply, StandIn

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.tools.media.vision.handler import vision_analyze
from hermes.tools.registry.types import ConversationState, ToolContext

pytestmark = [pytest.mark.platforms("linux"), requires_main]

DRIVER = r'''
import asyncio, json, sys
case = json.load(sys.stdin)
from tools import vision_tools
print(json.dumps({"result": asyncio.run(vision_tools._handle_vision_analyze(case["args"]))}))
'''


class Pillow:
    """`pm`'s answer for a host where the `vision` extra (Pillow) is installed."""

    def available(self, name: str) -> bool:
        return name == "vision"

    def supported(self, name: str) -> bool:
        return True

    def ensure(self, name: str) -> None:
        return None


def _png(width: int = 40, height: int = 30, fmt: str = "PNG") -> bytes:
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (width, height), (200, 30, 30)).save(out, format=fmt)
    return out.getvalue()


def _model(answer: str, status: int = 200) -> Any:
    def reply(request: Recorded) -> Reply:
        if status != 200:
            return Reply({"error": {"message": answer, "type": "invalid_request_error"}}, status)
        body = request.json()
        if body.get("stream"):
            chunks = [{"id": "c", "object": "chat.completion.chunk", "model": body["model"],
                       "choices": [{"index": 0, "delta": {"role": "assistant", "content": answer}}]},
                      {"id": "c", "object": "chat.completion.chunk", "model": body["model"],
                       "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}]
            text = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
            return Reply(text.encode(), headers={"Content-Type": "text/event-stream"})
        return Reply({"id": "c", "object": "chat.completion", "model": body["model"], "created": 0, "choices": [
            {"index": 0, "message": {"role": "assistant", "content": answer}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}})
    return reply


def _config(stand: StandIn, extra: str = "") -> str:
    return (f"model:\n  provider: custom\n  default: main-model\n  base_url: {stand.url}/v1\n  api_key: k-main\n"
            f"auxiliary:\n  vision:\n    provider: custom\n    model: vis-model\n    base_url: {stand.url}/v1\n"
            f"    api_key: k-vision\n" + extra)


def _files(root: Path) -> dict[str, str]:
    root.mkdir(parents=True, exist_ok=True)
    (root / "red.png").write_bytes(_png())
    (root / "red.bmp").write_bytes(_png(fmt="BMP"))
    (root / "pic.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" width="4" height="4"></svg>')
    (root / ".env").write_text("OPENAI_API_KEY=sk-secret\n")
    (root / "notes.txt").write_text("not an image")
    (root / "Screenshot 10.15.42\u202fAM.png").write_bytes(_png())
    return {"dir": str(root)}


def _cases(stand: StandIn, files: Path) -> list[dict[str, Any]]:
    data = "data:image/png;base64," + base64.b64encode(_png()).decode()
    return [
        {"name": "data-url", "args": {"image_url": data, "question": "What colour?"}},
        {"name": "file", "args": {"image_url": str(files / "red.png"), "question": "Describe"}},
        {"name": "file-uri", "args": {"image_url": f"file://{files / 'red.png'}", "question": "q"}},
        {"name": "bmp-normalized", "args": {"image_url": str(files / "red.bmp"), "question": "q"}},
        {"name": "region", "args": {"image_url": str(files / "red.png"), "question": "q", "region": [5, 5, 20, 15]}},
        {"name": "bad-region",
         "args": {"image_url": str(files / "red.png"), "question": "q", "region": [30, 30, 10, 10]}},
        {"name": "http-private", "args": {"image_url": f"{stand.url}/img/red.png", "question": "q"}},
        {"name": "http-allowed", "config": "security:\n  allow_private_urls: true\n",
         "args": {"image_url": f"{stand.url}/img/red.png", "question": "q"}},
        {"name": "http-404", "config": "security:\n  allow_private_urls: true\n",
         "args": {"image_url": f"{stand.url}/img/missing.png", "question": "q"}},
        {"name": "invisible-spelling", "args": {"image_url": str(files / "Screenshot 10.15.42 AM.png"),
                                                "question": "q"}},
        {"name": "missing-file", "args": {"image_url": str(files / "nope.png"), "question": "q"}},
        {"name": "not-image", "args": {"image_url": str(files / "notes.txt"), "question": "q"}},
        {"name": "svg", "args": {"image_url": str(files / "pic.svg"), "question": "q"}},
        {"name": "env-file", "args": {"image_url": str(files / ".env"), "question": "q"}},
        {"name": "ftp", "args": {"image_url": "ftp://example.com/x.png", "question": "q"}},
        {"name": "billing-error", "status": 402, "answer": "Payment Required: insufficient credits",
         "args": {"image_url": data, "question": "q"}},
    ]


def _main(case: dict[str, Any], config: str, root: Path) -> str:
    home = root / "main-home"
    home.mkdir(parents=True)
    (home / "config.yaml").write_text(config)
    env = {"PATH": "/usr/bin:/bin", "HOME": str(root), "BENCH_HOME": str(home), "BENCH_CWD": str(root)}
    proc = subprocess.run([str(launcher()), str(venv() / "bin" / "python"), "-c", DRIVER], input=json.dumps(case),
                          capture_output=True, text=True, env=env, timeout=300, check=False)
    assert proc.returncode == 0, proc.stderr[-3000:]
    return json.loads(proc.stdout.strip().splitlines()[-1])["result"]


def _ours(case: dict[str, Any], config: str, root: Path) -> str:
    path = root / "our-home"
    path.mkdir(parents=True)
    (path / "config.yaml").write_text(config)
    environ = {"HOME": str(root), "HERMES_HOME": str(path), "PATH": "/usr/bin:/bin"}
    ctx = ToolContext(home=Home.at(path), cwd=root, environ=environ, config=ConfigStore(path).load(lookup=environ.get),
                      session_id="s", platform="cli", state=ConversationState(), packages=Pillow())
    return vision_analyze(case["args"], ctx)


def _seen(requests: list[Recorded]) -> list[Any]:
    out = []
    for r in requests:
        if r.path.endswith("/chat/completions"):
            body = r.json()
            out.append({"model": body["model"], "messages": body["messages"], "temperature": body.get("temperature"),
                        "auth": r.headers.get("authorization")})
        else:
            out.append({"method": r.method, "path": r.path})
    return out


# Where this build differs from `main` on purpose, and what it promises instead.
INTENDED = {
    "billing-error": "After a refused call `main`'s auxiliary client probes the custom endpoint for a local runtime "
                     "(GET /api/v1/models, /api/tags, /v1/props, /props, /version) and quotes the OpenAI SDK's "
                     "exception text ('Error code: 402 - {...}'). This build's model layer makes the one call and "
                     "quotes the provider's own error message; the guidance sentence the model reads is the same.",
}
NAMES = ["data-url", "file", "file-uri", "bmp-normalized", "region", "bad-region", "http-private", "http-allowed",
         "http-404", "invisible-spelling", "missing-file", "not-image", "svg", "env-file", "ftp", "billing-error"]


@pytest.mark.parametrize("name", NAMES)
def test_vision_matches_main(name: str, tmp_path: Path) -> None:
    files = tmp_path / "files"
    _files(files)
    with StandIn() as stand:
        case = next(c for c in _cases(stand, files) if c["name"] == name)
        stand.routes["/v1/chat/completions"] = _model(case.get("answer", "A red rectangle."), case.get("status", 200))
        stand.routes["/img/red.png"] = Reply(_png(), headers={"Content-Type": "image/png"})
        config = _config(stand, case.get("config", ""))
        theirs = _main(case, config, tmp_path / "m")
        their_requests = _seen(stand.requests)
        stand.requests.clear()
        mine = _ours(case, config, tmp_path / "o")
        my_requests = _seen(stand.requests)
    if name in INTENDED:
        # The first request (what the model was asked) still agrees; see INTENDED for the rest.
        assert my_requests[:1] == their_requests[:1]
        assert json.loads(mine)["analysis"].split("Error: ")[0] == json.loads(theirs)["analysis"].split("Error: ")[0]
        return
    assert my_requests == their_requests
    assert json.loads(mine) == json.loads(theirs)
