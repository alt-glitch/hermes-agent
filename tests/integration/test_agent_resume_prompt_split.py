"""A resumed conversation on the Messages wire keeps its prompt's stable head as a cache breakpoint of its own
(harness 14d): the live requests send `system` as [stable head + cache_control, the rest + cache_control]; after
`Session.resume` the third request sends the same two blocks, not one merged block (before: the head's breakpoint
was gone for the rest of the conversation). Real `Session`, `tests/e2e/fake_provider.py` answering the Anthropic
Messages route."""

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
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


def test_a_prompt_repinned_elsewhere_is_never_split_at_a_stale_length(tmp_path: Path) -> None:
    """The stored head length belongs to the prompt it measured. When another writer re-pins the conversation's prompt
    without measuring it (main compacting a home the rewrite wrote, a cron result adopted), the resumed conversation
    sends the new prompt whole rather than cut at the old length."""
    home_dir, work, log = tmp_path / "home", tmp_path / "work", tmp_path / "requests.jsonl"
    home_dir.mkdir()
    work.mkdir()
    server = fake_provider.serve([{"text": "a"}, {"text": "b"}], log)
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
            sid = session.id
        repinned = "You are a prompt another writer pinned.\n\n" + "Other words for the same rules. " * 800
        with sqlite3.connect(home_dir / "state.db") as db:   # what main's compaction writes: a new pin, our keys kept
            digest = hashlib.sha256(repinned.encode()).hexdigest()
            db.execute("INSERT OR IGNORE INTO system_prompts (hash, prompt) VALUES (?, ?)", (digest, repinned))
            db.execute("UPDATE sessions SET system_prompt_hash = ?, system_prompt = NULL WHERE id = ?", (digest, sid))
        with Session.resume(home, sid, environ=env) as session:
            session.run_turn("two")
    finally:
        server.shutdown()
        server.server_close()
    bodies = [r["body"] for r in map(json.loads, log.read_text().splitlines()) if r["body"].get("tools")]
    assert len(bodies[0]["system"]) == 2                                   # the live split
    assert [block["text"] for block in bodies[1]["system"]] == [repinned]   # whole, never cut at the old length


def test_a_prompt_rebuilt_on_resume_is_split_at_its_own_stable_head(tmp_path: Path) -> None:
    """`hermes sessions refresh-prompts` after SOUL.md changed: the resumed conversation rebuilds its prompt
    (`main`'s prompt refresh) and splits it at the rebuilt prompt's stable head, the same head a new conversation
    on that SOUL.md sends, never at the length the old prompt measured; the next resume replays that split."""
    home_dir, work, log = tmp_path / "home", tmp_path / "work", tmp_path / "requests.jsonl"
    home_dir.mkdir()
    work.mkdir()
    server = fake_provider.serve([{"text": t} for t in "abcd"], log)
    try:
        (home_dir / "config.yaml").write_text(
            "model:\n  provider: anthropic\n  default: claude-sonnet-4-6\n"
            f"  base_url: http://127.0.0.1:{server.server_address[1]}\n"
            "auxiliary:\n  background_review:\n    enabled: false\n")
        env = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path), "HERMES_HOME": str(home_dir),
               "ANTHROPIC_API_KEY": "sk-ant-api03-test"}
        home = Home.at(home_dir)
        (home_dir / "SOUL.md").write_text("You are Ada.\n")
        with Session.open(home, environ=env, cwd=work, options=SessionOptions(source="cli")) as session:
            session.run_turn("one")
            sid = session.id
        (home_dir / "SOUL.md").write_text("You are Ada, a careful reviewer who reads every line twice.\n")
        refreshed = subprocess.run([str(Path(sys.executable).with_name("hermes")), "sessions", "refresh-prompts"],
                                   env=env, cwd=work, capture_output=True, text=True, stdin=subprocess.DEVNULL,
                                   timeout=120)
        assert refreshed.returncode == 0, refreshed.stderr
        with Session.resume(home, sid, environ=env) as session:
            session.run_turn("two")
        with Session.resume(home, sid, environ=env) as session:
            session.run_turn("three")
        with Session.open(home, environ=env, cwd=work, options=SessionOptions(source="cli")) as session:
            session.run_turn("new")
    finally:
        server.shutdown()
        server.server_close()
    bodies = [r["body"] for r in map(json.loads, log.read_text().splitlines()) if r["body"].get("tools")]
    first, rebuilt, replayed, fresh = ([block["text"] for block in body["system"]] for body in bodies)
    assert len(first) == len(rebuilt) == len(fresh) == 2
    assert "careful reviewer" not in first[0] and rebuilt[0] == fresh[0]   # cut at the rebuilt prompt's own head
    assert replayed == rebuilt                                             # and kept there on the next resume


def test_a_prompt_rebuilt_for_a_model_switch_also_settles_a_pending_refresh(tmp_path: Path) -> None:
    """A /model switch rebuilds the prompt on resume (`reprompt`). An operator's `hermes sessions refresh-prompts`
    pending then is satisfied by that rebuild: the next plain resume replays the stored prompt and does not rebuild
    it again (seen as SOUL.md's later edit not reaching the model), as a refresh's own rebuild is replayed."""
    home_dir, work, log = tmp_path / "home", tmp_path / "work", tmp_path / "requests.jsonl"
    home_dir.mkdir()
    work.mkdir()
    server = fake_provider.serve([{"text": t} for t in "abc"], log)
    try:
        (home_dir / "config.yaml").write_text(
            "model:\n  provider: anthropic\n  default: claude-sonnet-4-6\n"
            f"  base_url: http://127.0.0.1:{server.server_address[1]}\n"
            "auxiliary:\n  background_review:\n    enabled: false\n")
        env = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path), "HERMES_HOME": str(home_dir),
               "ANTHROPIC_API_KEY": "sk-ant-api03-test"}
        home = Home.at(home_dir)
        (home_dir / "SOUL.md").write_text("You are Ada.\n")
        with Session.open(home, environ=env, cwd=work, options=SessionOptions(source="cli")) as session:
            session.run_turn("one")
            sid = session.id
        refreshed = subprocess.run([str(Path(sys.executable).with_name("hermes")), "sessions", "refresh-prompts"],
                                   env=env, cwd=work, capture_output=True, text=True, stdin=subprocess.DEVNULL,
                                   timeout=120)
        assert refreshed.returncode == 0, refreshed.stderr
        (home_dir / "SOUL.md").write_text("You are Ada, a careful reviewer.\n")
        with Session.resume(home, sid, environ=env, reprompt=True) as session:
            session.run_turn("two")
        (home_dir / "SOUL.md").write_text("You are Ada, who now answers in verse.\n")
        with Session.resume(home, sid, environ=env) as session:
            session.run_turn("three")
    finally:
        server.shutdown()
        server.server_close()
    bodies = [r["body"] for r in map(json.loads, log.read_text().splitlines()) if r["body"].get("tools")]
    _first, switched, replayed = ("".join(block["text"] for block in body["system"]) for body in bodies)
    assert "careful reviewer" in switched
    assert replayed == switched and "verse" not in replayed
