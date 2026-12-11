"""video_analyze against `main`: the same video sources, the same config (`auxiliary.vision` pointed at a
local OpenAI-compatible stand-in), the same canned model answer. Compared: what reaches the model (the
prompt text, the `video_url` part's data URL, the model name, the temperature), the downloads made, and
the tool result. As in the vision comparison, `main`'s auxiliary client sends one non-streaming request
and this build's model layer streams, so `stream` and the stream options are not compared.
"""

import base64
import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from main_tree import launcher, requires_main, venv
from tests.integration.standin_http import Recorded, Reply, StandIn

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.tools.media.vision.video import video_analyze
from hermes.tools.registry.types import ConversationState, ToolContext

pytestmark = [pytest.mark.platforms("linux"), requires_main]

DRIVER = r'''
import asyncio, json, sys
case = json.load(sys.stdin)
from tools import vision_tools
print(json.dumps({"result": asyncio.run(vision_tools._handle_video_analyze(case["args"]))}))
'''
CLIP = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + bytes(range(256)) * 4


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


def _files(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / "clip.mp4").write_bytes(CLIP)
    (root / "clip.WEBM").write_bytes(CLIP)
    (root / "clip.mkv").write_bytes(CLIP)
    (root / "notes.txt").write_text("not a video")
    (root / "Screen Recording 10.15.42\u202fAM.mov").write_bytes(CLIP)
    (root / ".env").write_text("OPENAI_API_KEY=sk-secret\n")
    with (root / "huge.mp4").open("wb") as handle:     # sparse: base64 of 38 MB passes the 50 MB ceiling
        handle.truncate(38 * 1024 * 1024)


def _cases(stand: StandIn, files: Path) -> list[dict[str, Any]]:
    data = "data:video/mp4;base64," + base64.b64encode(CLIP).decode()
    allow = "security:\n  allow_private_urls: true\n"
    return [
        {"name": "file", "args": {"video_url": str(files / "clip.mp4"), "question": "What happens?"}},
        {"name": "file-uri", "args": {"video_url": f"file://{files / 'clip.mp4'}", "question": "q"}},
        {"name": "upper-suffix", "args": {"video_url": str(files / "clip.WEBM"), "question": "q"}},
        {"name": "mkv-as-mp4", "args": {"video_url": str(files / "clip.mkv"), "question": "q"}},
        {"name": "invisible-spelling",
         "args": {"video_url": str(files / "Screen Recording 10.15.42 AM.mov"), "question": "q"}},
        {"name": "unsupported", "args": {"video_url": str(files / "notes.txt"), "question": "q"}},
        {"name": "missing-file", "args": {"video_url": str(files / "nope.mp4"), "question": "q"}},
        {"name": "env-file", "args": {"video_url": str(files / ".env"), "question": "q"}},
        {"name": "too-large", "args": {"video_url": str(files / "huge.mp4"), "question": "q"}},
        {"name": "http-private", "args": {"video_url": f"{stand.url}/v/clip.mp4", "question": "q"}},
        {"name": "http-allowed", "config": allow, "args": {"video_url": f"{stand.url}/v/clip", "question": "q"}},
        {"name": "http-404", "config": allow, "args": {"video_url": f"{stand.url}/v/missing.mp4", "question": "q"}},
        {"name": "ftp", "args": {"video_url": "ftp://example.com/x.mp4", "question": "q"}},
        {"name": "data-url", "args": {"video_url": data, "question": "q"}},
        {"name": "video-model", "config": "  video:\n    model: vid-model\n",
         "args": {"video_url": str(files / "clip.mp4"), "question": "q"}},
        {"name": "blank-video-model", "config": "  video:\n    model: '  '\n",
         "args": {"video_url": str(files / "clip.mp4"), "question": "q"}},
        {"name": "empty-answer", "answer": "", "args": {"video_url": str(files / "clip.mp4"), "question": "q"}},
        {"name": "billing-error", "status": 402, "answer": "Payment Required: insufficient credits",
         "args": {"video_url": str(files / "clip.mp4"), "question": "q"}},
        {"name": "no-video-model", "status": 400, "answer": "This model does not support video input",
         "args": {"video_url": str(files / "clip.mp4"), "question": "q"}},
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
                      session_id="s", platform="cli", state=ConversationState())
    return video_analyze(case["args"], ctx)


def _seen(requests: list[Recorded]) -> list[Any]:
    out = []
    for r in requests:
        if r.path.endswith("/chat/completions"):
            body = r.json()
            out.append({"model": body["model"], "messages": body["messages"], "temperature": body.get("temperature"),
                        "auth": r.headers.get("authorization")})
        else:
            out.append({"method": r.method, "path": r.path, "accept": r.headers.get("accept")})
    return out


def _leftovers(home: Path) -> list[str]:
    return sorted(str(p.relative_to(home)) for sub in ("cache", "temp_video_files") if (home / sub).exists()
                  for p in (home / sub).rglob("*") if p.is_file())


# Where this build differs from `main` on purpose, and what it promises instead.
INTENDED = {
    "billing-error": "After a refused call `main`'s auxiliary client probes the custom endpoint for a local runtime "
                     "and quotes the OpenAI SDK's exception text; this build makes the one call and quotes the "
                     "provider's own message. The guidance sentence the model reads is the same.",
    "no-video-model": "As billing-error: the same guidance sentence, the provider's message quoted after it.",
    "http-404": "`main` retries every failed video download three times (2 s and 4 s apart), a 404 included; this "
                "build retries only what can succeed on retry (timeouts, 429, 5xx), as `main` does for images. The "
                "result the model reads is the same.",
}
NAMES = ["file", "file-uri", "upper-suffix", "mkv-as-mp4", "invisible-spelling", "unsupported", "missing-file",
         "env-file", "too-large", "http-private", "http-allowed", "http-404", "ftp", "data-url", "video-model",
         "blank-video-model", "empty-answer", "billing-error", "no-video-model"]


@pytest.mark.parametrize("name", NAMES)
def test_video_matches_main(name: str, tmp_path: Path) -> None:
    files = tmp_path / "files"
    _files(files)
    with StandIn() as stand:
        case = next(c for c in _cases(stand, files) if c["name"] == name)
        stand.routes["/v1/chat/completions"] = _model(case.get("answer", "A clip of a red ball."),
                                                      case.get("status", 200))
        stand.routes["/v/clip"] = Reply(CLIP, headers={"Content-Type": "video/mp4"})
        config = _config(stand, case.get("config", ""))
        theirs = _main(case, config, tmp_path / "m")
        their_requests = _seen(stand.requests)
        stand.requests.clear()
        mine = _ours(case, config, tmp_path / "o")
        my_requests = _seen(stand.requests)
    assert _leftovers(tmp_path / "o" / "our-home") == []
    if name in INTENDED:
        chat = [r for r in my_requests if "model" in r][:1]
        assert chat == [r for r in their_requests if "model" in r][:1]
        assert json.loads(mine)["analysis"].split("Error: ")[0] == json.loads(theirs)["analysis"].split("Error: ")[0]
        if name == "http-404":
            assert mine == theirs
        return
    assert my_requests == their_requests
    assert json.loads(mine) == json.loads(theirs)
