"""A resumed conversation on the Messages wire keeps its prompt's stable head as a cache breakpoint of its own
(harness 14d): the live requests send `system` as [stable head + cache_control, the rest + cache_control]; after
`Session.resume` the third request sends the same two blocks, not one merged block (before: the head's breakpoint
was gone for the rest of the conversation). Real `Session`, `tests/e2e/fake_provider.py` answering the Anthropic
Messages route."""

import json
import os
from pathlib import Path

from tests.e2e import fake_provider

from hermes.agent import Session, SessionOptions
from hermes.core.home import Home


def test_a_resumed_conversation_keeps_its_prompt_split(tmp_path: Path) -> None:
    home_dir, work, log = tmp_path / "home", tmp_path / "work", tmp_path / "requests.jsonl"
    home_dir.mkdir()
    work.mkdir()
    server = fake_provider.serve([{"text": "a"}, {"text": "b"}, {"text": "c"}], log)
    try:
        (home_dir / "config.yaml").write_text(
            "model:\n  provider: anthropic\n  default: claude-sonnet-4-6\n"
            f"  base_url: http://127.0.0.1:{server.server_address[1]}\n"
            "auxiliary:\n  background_review:\n    enabled: false\n")
        env = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path), "HERMES_HOME": str(home_dir),
               "ANTHROPIC_API_KEY": "sk-ant-api03-test"}
        home = Home.at(home_dir)
        with Session.open(home, environ=env, cwd=work, options=SessionOptions(source="cli")) as session:
            session.run_turn("one")
            session.run_turn("two")
            sid = session.id
        with Session.resume(home, sid, environ=env) as session:
            session.run_turn("three")
    finally:
        server.shutdown()
        server.server_close()
    bodies = [r["body"] for r in map(json.loads, log.read_text().splitlines()) if r["body"].get("tools")]
    shapes = [[(block["type"], block["text"], "cache_control" in block) for block in body["system"]]
              for body in bodies]
    assert len(shapes) == 3 and len(shapes[0]) == 2 and all(marked for _, _, marked in shapes[0])
    assert shapes[2] == shapes[1] == shapes[0]
