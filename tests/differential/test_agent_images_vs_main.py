"""Images a user attaches reach the model as `main` sends them, judged by the bytes `main` sends.

`main` runs `hermes chat -Q -q "<png path> describe these" --image <jpeg>` (a leading path is a dropped
image, `--image` another), then `--resume`s the session for one more turn. This tree runs both the
same commands and the equivalent pair of `Session` calls against the scripted provider.
Compared: every chat request (the system prompt and tools[] are
the prompt slice's and dropped), and every stored `messages` row (role, content, api_content).

- `native`: `model.supports_vision: true`, so the pictures go as `image_url` parts after a text part
  naming where each is kept (`cache/documents/native-inputs/<sha256>/<name>`; `main` names the copy
  `upload_<random>.<ext>`, this tree keeps the file's own name, so the name is normalized). The stored
  row is text, each picture a `[screenshot]` line; the resumed turn sends the pictures again.
- `text`: an unknown model, so each image is described by the `vision` side call first (the scripted
  provider answers every request without tools), and the turn's text carries the descriptions.
"""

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

CASES = {"native": "  supports_vision: true\n", "text": ""}
KEPT = re.compile(r"(native-inputs/[0-9a-f]{64}/)[^\]\s/\"]+")


def images(root: Path) -> tuple[Path, Path]:
    from PIL import Image

    root.mkdir(parents=True, exist_ok=True)
    png, jpeg = root / "red.png", root / "blue.jpg"
    Image.new("RGB", (4, 3), (200, 10, 10)).save(png)
    Image.new("RGB", (5, 2), (10, 10, 200)).save(jpeg, quality=90)
    return png, jpeg


def converse(side: str, root: Path, config: str, pictures: tuple[Path, Path]) -> tuple[list[Any], list[Any]]:
    home, work, log = root / side / "home", root / side / "work", root / side / "requests.jsonl"
    home.mkdir(parents=True)
    work.mkdir(parents=True)
    server = fake_provider.serve([{"text": "I see two colours."}, {"text": "Still two."}], log, "A small square.")
    url = f"http://127.0.0.1:{server.server_address[1]}/v1"
    try:
        (home / "config.yaml").write_text(f"model:\n  provider: custom\n  default: fake-model\n  base_url: {url}\n"
                                          + config)
        (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
        env = dict(os.environ, HERMES_HOME=str(home), BENCH_HOME=str(home), BENCH_CWD=str(work), TZ="UTC",
                   NO_COLOR="1", TERM="dumb")
        png, jpeg = pictures
        if side in {"main", "cli"}:
            exe = [str(oneshot.BSH), str(oneshot.MAIN_BIN)] if side == "main" else [
                str(Path(sys.executable).with_name("hermes"))]
            chat = [*exe, "chat", "-Q"]
            first = subprocess.run([*chat, "-q", f"{png} describe these", "--image", str(jpeg)], env=env, cwd=work,
                                   capture_output=True, text=True, timeout=600, stdin=subprocess.DEVNULL)
            assert first.returncode == 0, first.stderr[-2000:]
            session_id = sqlite3.connect(home / "state.db").execute("SELECT id FROM sessions").fetchone()[0]
            second = subprocess.run([*chat, "--resume", session_id, "-q", "and now?"], env=env, cwd=work,
                                    capture_output=True, text=True, timeout=600, stdin=subprocess.DEVNULL)
            assert second.returncode == 0, second.stderr[-2000:]
        else:
            options = SessionOptions(source="cli", platform="cli")
            with Session.open(Home.at(home), environ=env, cwd=work, options=options) as session:
                session.run_turn("describe these", images=[png, jpeg])
                session_id = session.id
            with Session.resume(Home.at(home), session_id, environ=env, options=options) as session:
                session.run_turn("and now?")
    finally:
        server.shutdown()
        server.server_close()
    tokens = ((str(home), "$HOME"), (str(work), "$WORK"), (str(png.parent), "$IMAGES"))
    bodies = [json.loads(line)["body"] for line in log.read_text().splitlines() if line]
    requests = [_request(body, tokens) for body in bodies if body.get("messages")]
    with sqlite3.connect(home / "state.db") as db:
        rows = [_clean(list(row), tokens) for row in
                db.execute("SELECT role, content, api_content FROM messages ORDER BY id")]
    return requests, rows


def _request(body: dict[str, Any], tokens: tuple[tuple[str, str], ...]) -> Any:
    body = {key: value for key, value in body.items() if key != "tools"}
    messages = body.get("messages") or []
    if body.get("stream") and messages and messages[0].get("role") == "system":
        body["messages"] = messages[1:]
    return _clean(body, tokens)


def _clean(node: Any, tokens: tuple[tuple[str, str], ...]) -> Any:
    if isinstance(node, str):
        for raw, token in tokens:
            node = node.replace(raw, token)
        return KEPT.sub(r"\1$NAME", node)
    if isinstance(node, list):
        return [_clean(item, tokens) for item in node]
    if isinstance(node, dict):
        return {key: _clean(value, tokens) for key, value in node.items()}
    return node


def _diff(main: Any, mine: Any) -> str:
    return "\n".join(difflib.unified_diff(json.dumps(main, indent=1, sort_keys=True).splitlines(),
                                          json.dumps(mine, indent=1, sort_keys=True).splitlines(),
                                          "main", "ours", lineterm="", n=2))


@pytest.mark.parametrize("case", sorted(CASES))
def test_attached_images_reach_the_model_as_main_sends_them(tmp_path: Path, case: str) -> None:
    pictures = images(tmp_path / "images")
    their_requests, their_rows = converse("main", tmp_path, CASES[case], pictures)
    our_requests, our_rows = converse("ours", tmp_path, CASES[case], pictures)
    assert len(our_requests) == len(their_requests), [len(our_requests), len(their_requests)]
    for n, (mine, main) in enumerate(zip(our_requests, their_requests, strict=True), start=1):
        assert mine == main, f"request {n} differs:\n{_diff(main, mine)}"
    assert our_rows == their_rows, _diff(their_rows, our_rows)
    if case == "native":  # the resumed turn sent the pictures again
        assert sum(p.get("type") == "image_url" for p in our_requests[-1]["messages"][0]["content"]) == 2
    cli_requests, cli_rows = converse("cli", tmp_path, CASES[case], pictures)
    assert cli_requests == their_requests, _diff(their_requests, cli_requests)
    assert cli_rows == their_rows, _diff(their_rows, cli_rows)
