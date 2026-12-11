"""x_search against `main`: the same arguments, credentials and `x_search:` config, xAI's Responses API
played by a local stand-in. `main`'s requests are moved to the stand-in at its HTTP adapter, ours by
`Endpoints`; compared are the request xAI receives (path, body, bearer, content type) and the result JSON,
refusals and xAI's error replies included. The User-Agent names each build's own version, so only its
product name is compared.
"""

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from main_tree import launcher, requires_main, venv
from tests.integration.standin_http import Recorded, Reply, StandIn

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.tools.registry.types import ConversationState, ToolContext
from hermes.tools.web import Endpoints, x_search_with

pytestmark = [pytest.mark.platforms("linux"), requires_main]

ORIGIN = "https://api.x.ai"
DRIVER = r"""
import json, os, sys
STAND = os.environ["STANDIN"]
import requests.adapters
_send = requests.adapters.HTTPAdapter.send
def send(self, request, **kw):
    request.url = request.url.replace("https://api.x.ai", STAND + "/api.x.ai")
    return _send(self, request, **kw)
requests.adapters.HTTPAdapter.send = send
case = json.load(sys.stdin)
from plugins.web.xai import x_search
print(json.dumps({"result": x_search._handle_x_search(case["args"])}))
"""

ANSWER = {
    "id": "resp_1", "object": "response", "model": "grok-4.5",
    "output": [{"type": "message", "role": "assistant", "content": [{
        "type": "output_text", "text": "People are discussing the launch.",
        "annotations": [{"type": "url_citation", "url": "https://x.com/a/status/1", "title": "1",
                         "start_index": 0, "end_index": 6}]}]}],
    "citations": ["https://x.com/a/status/1"],
}
BARE = {"id": "resp_2", "output": [{"type": "reasoning"}, {"type": "message", "content": [
    {"type": "text", "text": "From memory: nothing found."}, {"type": "output_text", "text": "  "}]}]}
KEY = {"XAI_API_KEY": "xai-key"}
LOGIN = json.dumps({"version": 1, "providers": {"xai-oauth": {"tokens": {
    "access_token": "oauth-tok", "refresh_token": "r", "expires_at": "2999-01-01T00:00:00+00:00"}}}})

CASES: dict[str, dict[str, Any]] = {
    "plain": {"env": KEY, "args": {"query": "  hermes launch  "}},
    "filters": {"env": KEY, "args": {"query": "q", "allowed_x_handles": ["@nous", " ", "x"],
                                     "from_date": "2025-01-01", "to_date": "2025-02-01",
                                     "enable_image_understanding": True, "enable_video_understanding": True}},
    "excluded": {"env": KEY, "args": {"query": "q", "excluded_x_handles": ["spam"]}},
    "degraded": {"env": KEY, "reply": BARE, "args": {"query": "q", "excluded_x_handles": ["spam"]}},
    "config": {"env": KEY, "config": "x_search:\n  model: grok-4-fast\n  reasoning_effort: High\n",
               "args": {"query": "q"}},
    "bad-effort": {"env": KEY, "config": "x_search:\n  reasoning_effort: max\n", "args": {"query": "q"}},
    "empty-query": {"env": KEY, "args": {"query": "   "}},
    "no-credentials": {"env": {}, "args": {"query": "q"}},
    "oauth-login": {"env": {}, "auth": LOGIN, "args": {"query": "q"}},
    "key-before-login": {"env": KEY, "auth": LOGIN, "args": {"query": "q"}},
    "both-handle-lists": {"env": KEY, "args": {"query": "q", "allowed_x_handles": ["a"],
                                               "excluded_x_handles": ["b"]}},
    "too-many-handles": {"env": KEY, "args": {"query": "q", "allowed_x_handles": [f"h{i}" for i in range(11)]}},
    "bad-date": {"env": KEY, "args": {"query": "q", "from_date": "2025/01/01"}},
    "reversed-window": {"env": KEY, "args": {"query": "q", "from_date": "2025-03-01", "to_date": "2025-02-01"}},
    "future-start": {"env": KEY, "args": {"query": "q", "from_date": "2999-01-01"}},
    "xai-401": {"env": KEY, "status": 401, "reply": {"code": "Unauthorized", "error": "Incorrect API key"},
                "args": {"query": "q"}},
    "xai-400-text": {"env": KEY, "status": 400, "reply": "bad request body", "args": {"query": "q"}},
    "xai-500-retried": {"env": KEY, "config": "x_search:\n  retries: 1\n", "status": 503,
                        "reply": {"error": "overloaded"}, "args": {"query": "q"}},
    "not-json": {"env": KEY, "reply": "<html>", "args": {"query": "q"}},
}


def _main(case: dict[str, Any], stand: StandIn, root: Path) -> str:
    home = root / "main-home"
    home.mkdir(parents=True)
    (home / "config.yaml").write_text(case.get("config", ""))
    if "auth" in case:
        (home / "auth.json").write_text(case["auth"])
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
    if "auth" in case:
        (path / "auth.json").write_text(case["auth"])
    environ = {"HOME": str(root), "HERMES_HOME": str(path), **case["env"]}
    ctx = ToolContext(home=Home.at(path), cwd=root, environ=environ, config=ConfigStore(path).load(lookup=environ.get),
                      session_id="s", platform="cli", state=ConversationState())
    return x_search_with(case["args"], ctx, Endpoints(stand.rebase([ORIGIN])))


def _seen(requests: list[Recorded]) -> list[dict[str, Any]]:
    return [{"method": r.method, "path": r.path, "body": r.json(), "auth": r.headers.get("authorization"),
             "type": r.headers.get("content-type"), "agent": r.headers.get("user-agent", "").split("/")[0]}
            for r in requests]


@pytest.mark.parametrize("name", list(CASES))
def test_x_search_matches_main(name: str, tmp_path: Path) -> None:
    case = CASES[name]
    with StandIn() as stand:
        body = case.get("reply", ANSWER)
        stand.routes["POST /api.x.ai/v1/responses"] = Reply(body, case.get("status", 200))
        theirs = _main(case, stand, tmp_path / "m")
        their_requests = _seen(stand.requests)
        stand.requests.clear()
        mine = _ours(case, stand, tmp_path / "o")
        my_requests = _seen(stand.requests)
    assert my_requests == their_requests
    assert json.loads(mine) == json.loads(theirs)
    assert "xai-key" not in mine and "oauth-tok" not in mine
