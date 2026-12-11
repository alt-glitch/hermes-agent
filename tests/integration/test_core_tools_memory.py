"""The `memory` tool on a real home: what lands in `memories/`, what two conversations sharing a
home see of each other's writes, and the guards that keep a store file from being wiped."""
from __future__ import annotations

import dataclasses
import json
import os
import threading
from pathlib import Path
from typing import Any

import pytest

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.tools.knowledge.memory.handler import memory
from hermes.tools.registry.types import ConversationState, ToolContext

pytestmark = pytest.mark.platforms("posix")


def _ctx(home: Path, config: str = "") -> ToolContext:
    home.mkdir(exist_ok=True)
    if config:
        (home / "config.yaml").write_text(config, encoding="utf-8")
    environ = {"HOME": str(home), "PATH": os.environ.get("PATH", "")}
    return ToolContext(home=Home.at(home), cwd=home, environ=environ, config=ConfigStore(home).load(lookup=environ.get),
                       session_id="s", platform="cli", state=ConversationState())


def _call(ctx: ToolContext, *ops: dict[str, Any], target: str = "memory") -> dict[str, Any]:
    return json.loads(memory({"target": target, "operations": list(ops)}, ctx))


def test_entries_land_in_the_file_the_prompt_reads(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path / "home")
    assert _call(ctx, {"action": "add", "content": "Project uses uv"}, {"action": "add", "content": "Tabs"})["success"]
    assert _call(ctx, {"action": "add", "content": "Ada, staff engineer"}, target="user")["entry_count"] == 1
    memories = tmp_path / "home" / "memories"
    assert (memories / "MEMORY.md").read_text(encoding="utf-8") == "Project uses uv\n§\nTabs"
    assert (memories / "USER.md").read_text(encoding="utf-8") == "Ada, staff engineer"


def test_two_conversations_on_one_home_keep_each_others_entries(tmp_path: Path) -> None:
    """Each write re-reads the file under its lock, so neither conversation saves a stale view."""
    first, second = _ctx(tmp_path / "home"), _ctx(tmp_path / "home")
    _call(first, {"action": "add", "content": "from first"})
    _call(second, {"action": "add", "content": "from second"})
    _call(first, {"action": "patch", "old_text": "second", "content": "the second"})
    text = (tmp_path / "home" / "memories" / "MEMORY.md").read_text(encoding="utf-8")
    assert text == "from first\n§\nfrom the second"


def test_concurrent_writers_lose_nothing(tmp_path: Path) -> None:
    contexts = [_ctx(tmp_path / "home") for _ in range(4)]

    def write(n: int) -> None:
        for i in range(10):
            assert _call(contexts[n], {"action": "add", "content": f"w{n} fact {i}"})["success"]

    threads = [threading.Thread(target=write, args=(n,)) for n in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    entries = (tmp_path / "home" / "memories" / "MEMORY.md").read_text(encoding="utf-8").split("\n§\n")
    assert sorted(entries) == sorted(f"w{n} fact {i}" for n in range(4) for i in range(10))


def test_an_unreadable_store_is_refused_not_wiped(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path / "home")
    store = tmp_path / "home" / "memories" / "MEMORY.md"
    store.parent.mkdir(parents=True)
    store.write_bytes(b"keep me\n\xa7\nlatin-1 section sign")
    answer = _call(ctx, {"action": "add", "content": "new"})
    assert answer["success"] is False and "could not be read right now" in answer["error"]
    assert store.read_bytes() == b"keep me\n\xa7\nlatin-1 section sign"


def test_failed_consolidations_are_capped_per_turn(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path / "home")
    _call(ctx, {"action": "add", "content": "only entry"})
    misses = [_call(ctx, {"action": "remove", "old_text": "absent"}) for _ in range(4)]
    assert [m.get("done") for m in misses] == [None, None, None, True]
    next_turn = dataclasses.replace(ctx, turn=ctx.turn + 1)
    assert "done" not in _call(next_turn, {"action": "remove", "old_text": "absent"})
    _call(next_turn, {"action": "add", "content": "progress"})  # a success starts the count over
    assert all("done" not in _call(next_turn, {"action": "remove", "old_text": "absent"}) for _ in range(3))


def test_config_limits_and_disabled_stores(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path / "home", "memory:\n  memory_char_limit: 10\n  user_profile_enabled: false\n")
    over = _call(ctx, {"action": "add", "content": "eleven char"})
    assert over["success"] is False and over["usage"] == "0/10"
    assert _call(ctx, {"action": "add", "content": "x"}, target="user")["error"] == (
        "Built-in USER.md writes are disabled in memory config.")
    assert not (tmp_path / "home" / "memories" / "USER.md").exists()


def test_a_snapshot_is_kept_before_an_oversized_entry_is_deleted(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path / "home", "memory:\n  memory_char_limit: 20\n")
    store = tmp_path / "home" / "memories" / "MEMORY.md"
    store.parent.mkdir(parents=True)
    store.write_text("ok\n§\n" + "pasted without a delimiter " * 3, encoding="utf-8")
    answer = _call(ctx, {"action": "remove", "old_text": "pasted"})
    assert answer["success"] is True
    backup = Path(answer["drift_backup"])
    assert backup.name.startswith("MEMORY.md.bak.") and "pasted without" in backup.read_text(encoding="utf-8")
    assert store.read_text(encoding="utf-8") == "ok"
