"""skill_manage on real homes: staged writes replay, the audit ledger restores what it recorded, a
rolled-back batch repairs a symlinked skill in place, concurrent batches never lose a write, and
skills in external directories are edited where they live."""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any

import pytest

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.tools.knowledge.skills.manage import replay, skill_manage
from hermes.tools.registry.types import ConversationState, ToolContext

pytestmark = pytest.mark.platforms("posix")


def skill(name: str, body: str = "Step one.\n") -> str:
    return f"---\nname: {name}\ndescription: Use when testing.\n---\n\n{body}"


def _ctx(root: Path, config: str = "") -> ToolContext:
    home = root / "home"
    home.mkdir(exist_ok=True)
    (home / "config.yaml").write_text(config, encoding="utf-8")
    environ = {"HOME": str(root), "PATH": os.environ.get("PATH", ""), "TMPDIR": str(root)}
    return ToolContext(home=Home.at(home), cwd=root, environ=environ, config=ConfigStore(home).load(lookup=environ.get),
                       session_id="it", platform="cli", state=ConversationState())


def _call(ctx: ToolContext, *ops: dict[str, Any]) -> dict[str, Any]:
    return json.loads(skill_manage({"operations": list(ops)}, ctx))


def test_a_staged_batch_writes_nothing_until_replayed(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path, "skills:\n  write_approval: true\n")
    staged = _call(ctx, {"action": "create", "name": "demo", "content": skill("demo")},
                   {"action": "write_file", "name": "demo", "file_path": "references/a.md", "file_content": "a"})
    assert staged["staged"] and not (tmp_path / "home" / "skills" / "demo").exists()
    record = json.loads((tmp_path / "home" / "pending" / "skills" / f"{staged['pending_id']}.json").read_text())
    assert record["summary"] == "batch(2 ops: create, write_file) on demo"
    applied = json.loads(replay(record["payload"], ctx))
    assert applied["success"] and applied["operations_applied"] == 2
    assert (tmp_path / "home" / "skills" / "demo" / "references" / "a.md").read_text() == "a"


def test_the_ledger_holds_before_and_after_bytes(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path)
    _call(ctx, {"action": "create", "name": "demo", "content": skill("demo")})
    _call(ctx, {"action": "patch", "name": "demo", "old_string": "Step one.", "new_string": "Step two."})
    _call(ctx, {"action": "delete", "name": "demo"})
    home = tmp_path / "home"
    rows = [json.loads(line) for line in (home / "skills" / ".curator_ledger.jsonl").read_text().splitlines()]
    assert [r["action"] for r in rows] == ["create", "patch", "delete"]
    blob = home / ".curator_backups" / "blobs"
    patch = rows[1]
    assert (blob / patch["before"][0]["sha256"]).read_text().endswith("Step one.\n")
    assert (blob / patch["after"][0]["sha256"]).read_text().endswith("Step two.\n")
    assert rows[2]["after"] == [] and rows[2]["evidence"] == {"absorbed_into": None, "archived": False,
                                                               "session_id": "it"}
    usage = json.loads((home / "skills" / ".usage.json").read_text())
    assert "demo" not in usage


def test_rollback_repairs_a_symlinked_skill_in_place(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path)
    shared = tmp_path / "shared" / "demo"
    shared.mkdir(parents=True)
    (shared / "SKILL.md").write_text(skill("demo"))
    (tmp_path / "home" / "skills").mkdir(parents=True)
    (tmp_path / "home" / "skills" / "demo").symlink_to(shared)
    failed = _call(ctx, {"action": "patch", "name": "demo", "old_string": "Step one.", "new_string": "Changed."},
                   {"action": "write_file", "name": "demo", "file_path": "references/n.md", "file_content": "n"},
                   {"action": "patch", "name": "demo", "old_string": "absent", "new_string": "x"})
    assert failed["failed_index"] == 2 and "all touched skills rolled back" in failed["error"]
    assert (tmp_path / "home" / "skills" / "demo").is_symlink()
    assert (shared / "SKILL.md").read_text() == skill("demo")
    assert not (shared / "references").exists()


def test_concurrent_batches_on_one_skill_lose_no_write(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path)
    _call(ctx, {"action": "create", "name": "demo", "content": skill("demo", "".join(f"line {i}\n" for i in range(8)))})
    results: list[dict[str, Any]] = []

    def edit(i: int) -> None:
        results.append(_call(ctx, {"action": "patch", "name": "demo", "old_string": f"line {i}\n",
                                   "new_string": f"edited {i}\n"}))
    threads = [threading.Thread(target=edit, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert all(r["success"] for r in results)
    text = (tmp_path / "home" / "skills" / "demo" / "SKILL.md").read_text()
    assert all(f"edited {i}\n" in text for i in range(8))


def test_external_skills_are_edited_where_they_live(tmp_path: Path) -> None:
    external = tmp_path / "ext"
    (external / "tool").mkdir(parents=True)
    (external / "tool" / "SKILL.md").write_text(skill("tool"))
    ctx = _ctx(tmp_path, f"skills:\n  external_dirs: [{external}]\n  create_dir: made\n")
    patched = _call(ctx, {"action": "patch", "name": "tool", "old_string": "Step one.", "new_string": "External."})
    assert patched["success"] and "External." in (external / "tool" / "SKILL.md").read_text()
    created = _call(ctx, {"action": "create", "name": "fresh", "content": skill("fresh")})
    assert created["success"] and (tmp_path / "home" / "made" / "fresh" / "SKILL.md").exists()
    deleted = _call(ctx, {"action": "delete", "name": "tool"})
    assert deleted["success"] and not (external / "tool").exists() and external.is_dir()
