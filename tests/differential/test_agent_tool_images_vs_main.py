"""A tool result that carries a picture reaches the model as `main` sends it, judged by the bytes `main` sends.

The model asks `vision_analyze` to look at a local PNG. `main` runs `hermes chat -Q -q "look"`, then
`--resume`s the session for one more turn; this tree runs `Session.run_turn("look")`, then
`Session.resume` and one more turn. Both talk to the scripted provider. Compared: every request of the
conversation (the system prompt and tools[] are the prompt slice's and dropped; the `vision` side
call is not, its transport differs on purpose, see `test_tools_vision_vs_main.py`), and every stored
`messages` row (role, content, api_content).

- `native`: `model.supports_vision: true`. The tool hands the picture over: the tool row is a text part
  and an `image_url` part; it is stored as text with a `[screenshot]` line, and that text is what the
  resumed turn sends.
- `text`: an unknown model. The side model describes the image; the tool row is its JSON answer.
- `mcp`: on the vision route the model calls the stand-in MCP server's `photo` tool (through `tool_call`):
  the row is the JSON text naming the cached file, the attachment line and the picture. The cached
  file's name is random on both sides, so it is normalized.
"""
from __future__ import annotations

import difflib
import json
import os
import re
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from tests.differential import oneshot
from tests.e2e import fake_provider

from hermes.agent import Session, SessionOptions
from hermes.core.home import Home

pytestmark = pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine")

VISION = "  supports_vision: true\n"
SERVER = Path(__file__).parents[1] / "integration" / "mcp_servers" / "server.py"
MCP = f"mcp_servers:\n  test:\n    command: {sys.executable}\n    args: [\"{SERVER}\", \"--mode\", \"tools,photo\"]\n"
CASES = {"native": VISION, "text": "", "mcp": VISION + MCP}
CACHED = re.compile(r"(cache/images/)[^\s\"\\]+")


def image(root: Path) -> Path:
    from PIL import Image

    root.mkdir(parents=True, exist_ok=True)
    png = root / "red.png"
    Image.new("RGB", (6, 4), (200, 10, 10)).save(png)
    return png


def converse(side: str, root: Path, case: str, png: Path) -> tuple[list[Any], list[Any]]:
    home, work, log = root / side / "home", root / side / "work", root / side / "requests.jsonl"
    home.mkdir(parents=True)
    work.mkdir(parents=True)
    config = CASES[case]
    look = {"name": "vision_analyze", "arguments": {"image_url": str(png), "question": "what colour?"}}
    if case == "mcp":
        look = {"name": "tool_call", "arguments": {"calls": [{"name": "mcp__test__photo", "arguments": {}}]}}
    steps = [{"tool_calls": [look]}, {"text": "Red."}, {"text": "Still red."}]
    server = fake_provider.serve(steps, log, "A small red square.")
    url = f"http://127.0.0.1:{server.server_address[1]}/v1"
    try:
        (home / "config.yaml").write_text(f"model:\n  provider: custom\n  default: fake-model\n  base_url: {url}\n"
                                          + config)
        (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
        env = dict(os.environ, HERMES_HOME=str(home), BENCH_HOME=str(home), BENCH_CWD=str(work), TZ="UTC",
                   NO_COLOR="1", TERM="dumb")
        if side == "main":
            main = [str(oneshot.BSH), str(oneshot.MAIN_BIN), "chat", "-Q"]
            first = subprocess.run([*main, "-q", "look"], env=env, cwd=work, capture_output=True, text=True,
                                   timeout=600, stdin=subprocess.DEVNULL)
            assert first.returncode == 0, first.stderr[-2000:]
            session_id = sqlite3.connect(home / "state.db").execute("SELECT id FROM sessions").fetchone()[0]
            second = subprocess.run([*main, "--resume", session_id, "-q", "and now?"], env=env, cwd=work,
                                    capture_output=True, text=True, timeout=600, stdin=subprocess.DEVNULL)
            assert second.returncode == 0, second.stderr[-2000:]
        else:
            options = SessionOptions(source="cli", platform="cli")
            with Session.open(Home.at(home), environ=env, cwd=work, options=options) as session:
                session.run_turn("look")
                session_id = session.id
            with Session.resume(Home.at(home), session_id, environ=env, options=options) as session:
                session.run_turn("and now?")
    finally:
        server.shutdown()
        server.server_close()
    tokens = ((str(home), "$HOME"), (str(work), "$WORK"), (str(png.parent), "$IMAGES"))
    bodies = [json.loads(line)["body"] for line in log.read_text().splitlines() if line]
    requests = [_request(body, tokens) for body in bodies if body.get("tools")]
    with sqlite3.connect(home / "state.db") as db:
        rows = [_clean(list(row), tokens) for row in
                db.execute("SELECT role, content, api_content FROM messages ORDER BY id")]
    return requests, rows


def _request(body: dict[str, Any], tokens: tuple[tuple[str, str], ...]) -> Any:
    body = {key: value for key, value in body.items() if key != "tools"}
    body["messages"] = [m for m in body.get("messages") or [] if m.get("role") != "system"]
    return _clean(body, tokens)


def _clean(node: Any, tokens: tuple[tuple[str, str], ...]) -> Any:
    if isinstance(node, str):
        for raw, token in tokens:
            node = node.replace(raw, token)
        return CACHED.sub(r"\1$NAME", node)
    if isinstance(node, list):
        return [_clean(item, tokens) for item in node]
    if isinstance(node, dict):
        return {key: _clean(value, tokens) for key, value in node.items()}
    return node


def _diff(main: Any, mine: Any) -> str:
    return "\n".join(difflib.unified_diff(json.dumps(main, indent=1, sort_keys=True).splitlines(),
                                          json.dumps(mine, indent=1, sort_keys=True).splitlines(),
                                          "main", "ours", lineterm="", n=2))


NOT_YET = pytest.mark.xfail(strict=True, reason=(
    "a Session has no MCP hub yet (`ToolContext.mcp` is never set by hermes.agent), and this tree does not "
    "wrap untrusted tool text in main's `<untrusted_tool_result>` block (agent/tool_dispatch_helpers.py "
    "`_maybe_wrap_untrusted`), which main applies to each text part of the MCP picture row"))


@pytest.mark.parametrize("case", [pytest.param(c, marks=NOT_YET) if c == "mcp" else c for c in sorted(CASES)])
def test_a_tool_picture_reaches_the_model_as_main_sends_it(tmp_path: Path, case: str) -> None:
    png = image(tmp_path / "images")
    their_requests, their_rows = converse("main", tmp_path, case, png)
    our_requests, our_rows = converse("ours", tmp_path, case, png)
    assert len(our_requests) == len(their_requests), [len(our_requests), len(their_requests)]
    for n, (mine, main) in enumerate(zip(our_requests, their_requests, strict=True), start=1):
        assert mine == main, f"request {n} differs:\n{_diff(main, mine)}"
    assert our_rows == their_rows, _diff(their_rows, our_rows)
    tool = [m["content"] for m in our_requests[1]["messages"] if m.get("role") == "tool"]
    assert isinstance(tool[0], list) is (case != "text")
