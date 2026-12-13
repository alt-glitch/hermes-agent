"""The Star Map's wire against real homes: `learning.graph` reads the skills and memory files a profile
has, `learning.node`/`learning.edit`/`learning.delete` change them the way main's journey does, and a
new backend process reads what the last one wrote.

Every case builds its home from files (SKILL.md trees, `.usage.json`, MEMORY.md/USER.md, config.yaml)
and talks to `python -m hermes.rpc --stdio`; nothing in the project is patched.
"""

import json
import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.tools.knowledge.memory.handler import memory as memory_tool
from hermes.tools.knowledge.memory.store_file import DELIMITER
from hermes.tools.registry.types import ConversationState, ToolContext


class Backend:
    """One profile backend over stdio. `bundled` is its shipped skills dir (none by default)."""

    def __init__(self, home: Path, bundled: Path | None = None) -> None:
        env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
        env.update(HERMES_HOME=str(home), TZ="UTC", HERMES_BUNDLED_SKILLS=str(bundled or home / "no-bundled-skills"))
        self.proc = subprocess.Popen([sys.executable, "-m", "hermes.rpc", "--stdio"], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, cwd=home)
        self.next_id = 0
        assert "result" in self.call("hello", {"protocol": 1, "client": "test"})

    def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        assert self.proc.stdin is not None and self.proc.stdout is not None
        self.next_id += 1
        frame = {"jsonrpc": "2.0", "id": self.next_id, "method": method, "params": params or {}}
        self.proc.stdin.write((json.dumps(frame) + "\n").encode())
        self.proc.stdin.flush()
        while True:
            line = self.proc.stdout.readline()
            assert line, self.proc.stderr.read().decode() if self.proc.stderr else "eof"
            message = json.loads(line)
            if message.get("method") == "event":
                continue
            assert message["id"] == self.next_id
            return message

    def ok(self, method: str, params: dict[str, Any] | None = None) -> Any:
        reply = self.call(method, params)
        assert "result" in reply, reply
        return reply["result"]

    def error(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        reply = self.call(method, params)
        assert "error" in reply, reply
        return reply["error"]

    def graph(self) -> dict[str, Any]:
        return self.ok("learning.graph")

    def memory_ids(self) -> dict[str, str]:
        """Each memory node's label to the id the map sends back."""
        return {n["label"]: n["id"] for n in self.graph()["nodes"] if n["kind"] == "memory"}

    def close(self) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.close()
        assert self.proc.wait(timeout=10) == 0


def skill(root: Path, rel: str, name: str, *, extra: str = "", body: str = "") -> Path:
    """A SKILL.md at `<root>/<rel>/SKILL.md`."""
    path = root / rel / "SKILL.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"---\nname: {name}\ndescription: {name} does a thing.\n{extra}---\n\n# {name}\n{body}",
                    encoding="utf-8")
    return path


def usage(home: Path, records: dict[str, dict[str, Any]]) -> None:
    (home / "skills").mkdir(parents=True, exist_ok=True)
    (home / "skills" / ".usage.json").write_text(json.dumps(records), encoding="utf-8")


def memories(home: Path, name: str, *items: str, encoding: str = "utf-8") -> Path:
    path = home / "memories" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(DELIMITER.join(items), encoding=encoding)
    return path


def entries(path: Path) -> list[str]:
    return [e.strip() for e in path.read_text(encoding="utf-8-sig").split(DELIMITER) if e.strip()]


@pytest.fixture
def home(tmp_path: Path) -> Path:
    path = tmp_path / "home"
    path.mkdir()
    return path


@pytest.fixture
def backend(home: Path) -> Iterator[Backend]:
    client = Backend(home)
    try:
        yield client
    finally:
        client.close()


# --- the graph ------------------------------------------------------------------------------------


def test_an_empty_home_has_an_empty_graph(backend: Backend) -> None:
    result = backend.graph()
    assert (result["nodes"], result["edges"], result["memory"], result["clusters"]) == ([], [], [], [])
    assert result["stats"]["nodes"] == 0 and result["stats"]["isolated_pct"] == 100.0


def test_only_learned_skills_are_milestones(home: Path, tmp_path: Path) -> None:
    """Agent-created and /learn skills show before their first use and a used skill shows; a hand-written
    unused one does not; a mount from skills.external_dirs never does, even used (main #108032), and does
    not make the skills after it external; a skill named like a bundled one is the bundled one; a force
    install's `.hermes-dist` leftover is no second copy."""
    skills = home / "skills"
    for rel, name in (("coding/agent-made", "agent-made"), ("coding/taught", "taught"), ("coding/used-one", "used-one"),
                      ("notes/hand-written", "hand-written"), (".hermes-dist/agent-made.old-1", "agent-made-old"),
                      ("planning/plan", "plan"), ("zz/after-mount", "after-mount")):
        skill(skills, rel, name)
    external = tmp_path / "external"
    skill(external, "mounted", "mounted")
    (skills / "mounted").symlink_to(external / "mounted", target_is_directory=True)
    (home / "config.yaml").write_text(f"skills:\n  external_dirs: [{external}]\n", encoding="utf-8")
    bundled = tmp_path / "bundled"
    skill(bundled, "plan", "plan")
    usage(home, {"agent-made": {"created_by": "agent"}, "taught": {"created_by": "learn"},
                 "used-one": {"use_count": 2}, "mounted": {"use_count": 9, "created_by": "agent"},
                 "plan": {"use_count": 4}, "agent-made-old": {"created_by": "agent"},
                 "after-mount": {"created_by": "agent"}})
    client = Backend(home, bundled)
    try:
        names = {n["id"] for n in client.graph()["nodes"] if n["kind"] == "skill"}
    finally:
        client.close()
    assert names == {"agent-made", "taught", "used-one", "after-mount"}


def test_skill_nodes_carry_main_s_fields(home: Path, backend: Backend) -> None:
    """The category is the frontmatter's (top level or metadata.hermes), else the directory above the
    skill; the time is the newest activity key in order, an ISO stamp read as UTC, else the file's mtime;
    related_skills give undirected edges between learned skills only, once, never to itself."""
    skills = home / "skills"
    skill(skills, "dir-a/alpha", "alpha", extra="category: research\nrelated_skills: [beta, alpha, ghost]\n")
    skill(skills, "dir-b/beta", "beta",
          extra="metadata:\n  hermes:\n    category: writing\n    related_skills: [alpha]\n")
    gamma = skill(skills, "gamma", "gamma")
    os.utime(gamma, (1_700_000_000, 1_700_000_000))
    usage(home, {
        "alpha": {"created_by": "agent", "last_used_at": "2026-11-20T10:00:00",
                  "created_at": "2026-01-01T00:00:00+00:00", "use_count": 3, "pinned": True, "state": "stale"},
        "beta": {"created_by": "learn", "created_at": 1_790_000_000},
        "gamma": {"use_count": "2"},
    })
    result = backend.graph()
    nodes = {n["id"]: n for n in result["nodes"]}
    assert nodes["alpha"] == {"kind": "skill", "id": "alpha", "timestamp": 1_795_168_800,
                              "category": "research", "use_count": 3, "state": "stale", "created_by": "agent",
                              "pinned": True}
    assert nodes["beta"]["category"] == "writing" and nodes["beta"]["timestamp"] == 1_790_000_000
    assert nodes["gamma"]["category"] == "skills" and nodes["gamma"]["timestamp"] == 1_700_000_000
    assert nodes["gamma"]["use_count"] == 2 and nodes["gamma"]["created_by"] is None
    assert result["edges"] == [{"source": "alpha", "target": "beta"}]
    assert result["stats"] == {
        "nodes": 3, "related_edges": 1, "edges_per_node": 0.333, "linked_nodes": 2, "isolated_pct": 33.3,
        "categories": 3, "agent_created": 1, "used": 2,
        "top_categories": [{"category": "research", "count": 1}, {"category": "writing", "count": 1},
                           {"category": "skills", "count": 1}],
        "memory_nodes": 0, "memory_skill_edges": 0, "learned_skills": 3}


def test_memory_entries_are_cards_and_nodes(home: Path, backend: Backend) -> None:
    """MEMORY.md then USER.md, split on the store's delimiter; a Notepad BOM is not part of the first
    title; a long first line is cut at 80 with an ellipsis; the time is the file's mtime plus the index;
    the id names the entry's position and its text's digest."""
    long_line = "# " + "x" * 100
    mem = memories(home, "MEMORY.md", "Project uses pytest with xdist\nsecond line", long_line, encoding="utf-8-sig")
    user = memories(home, "USER.md", "User prefers concise responses")
    os.utime(mem, (1_800_000_000, 1_800_000_000))
    os.utime(user, (1_800_000_100, 1_800_000_100))
    result = backend.graph()
    cards = result["memory"]
    assert [(c["source"], c["title"], c["timestamp"]) for c in cards] == [
        ("memory", "Project uses pytest with xdist", 1_800_000_000),
        ("memory", "x" * 80 + "…", 1_800_000_001),
        ("profile", "User prefers concise responses", 1_800_000_100)]
    assert cards[0]["body"] == "Project uses pytest with xdist\nsecond line"
    ids = [n["id"] for n in result["nodes"]]
    assert ids == [f"memory:memory:0:{cards[0]['fingerprint']}", f"memory:memory:1:{cards[1]['fingerprint']}",
                   f"memory:profile:2:{cards[2]['fingerprint']}"]
    assert result["nodes"][2] == {"kind": "memory", "id": ids[2], "label": "User prefers concise responses",
                                  "source": "profile", "timestamp": 1_800_000_100}
    assert result["clusters"] == [{"category": "memory", "count": 3}]


def test_memory_links_to_the_skills_its_text_names(home: Path, backend: Backend) -> None:
    """Top four skills per entry: six when the entry names the skill, plus one per shared word (3+ letters),
    ties by name; an entry sharing nothing links nowhere."""
    for name in ("pytest-runner", "docker-build", "git-flow", "xdist-tuning", "pytest-plugins", "unrelated"):
        skill(home / "skills", name, name)
    usage(home, {name: {"created_by": "agent"} for name in
                 ("pytest-runner", "docker-build", "git-flow", "xdist-tuning", "pytest-plugins", "unrelated")})
    memories(home, "MEMORY.md", "Use pytest-runner with xdist and docker, and plugins for pytest", "nothing alike")
    result = backend.graph()
    first = next(n["id"] for n in result["nodes"] if n["kind"] == "memory")
    linked = [e["target"] for e in result["edges"] if e["source"] == first]
    assert linked == ["pytest-runner", "pytest-plugins", "docker-build", "xdist-tuning"]
    assert result["stats"]["memory_skill_edges"] == 4
    ids = {n["id"] for n in result["nodes"]}
    assert all(e["source"] in ids and e["target"] in ids for e in result["edges"])


# --- one memory ------------------------------------------------------------------------------------


def test_memory_edit_and_delete_write_the_store_s_format_and_survive_a_restart(home: Path) -> None:
    path = memories(home, "MEMORY.md", "alpha note\nline two", "beta note")
    memories(home, "USER.md", "user profile note")
    first = Backend(home)
    try:
        ids = first.memory_ids()
        detail = first.ok("learning.node", {"id": ids["alpha note"]})
        assert (detail["kind"], detail["content"], detail["label"]) == ("memory", "alpha note\nline two", "alpha note")
        assert first.ok("learning.edit", {"id": ids["alpha note"], "content": "  alpha rewritten \n"})["message"] == (
            "updated memory in MEMORY.md")
        assert path.read_text(encoding="utf-8") == DELIMITER.join(["alpha rewritten", "beta note"])
        assert first.ok("learning.delete", {"id": ids["user profile note"]})["message"] == "deleted memory from USER.md"
        assert (home / "memories" / "USER.md").read_text(encoding="utf-8") == ""
    finally:
        first.close()
    second = Backend(home)
    try:
        assert set(second.memory_ids()) == {"alpha rewritten", "beta note"}
    finally:
        second.close()


def test_a_bom_file_is_edited_through_the_id_the_graph_gave(home: Path, backend: Backend) -> None:
    path = memories(home, "MEMORY.md", "alpha note", "beta note", encoding="utf-8-sig")
    ids = backend.memory_ids()
    assert "alpha note" in ids
    backend.ok("learning.edit", {"id": ids["alpha note"], "content": "alpha sans bom"})
    assert entries(path) == ["alpha sans bom", "beta note"]


@pytest.mark.parametrize("op", ["edit", "delete"])
def test_a_shifted_list_still_names_the_clicked_entry_and_a_gone_one_is_stale(home: Path, backend: Backend,
                                                                               op: str) -> None:
    """An earlier entry removed between drawing the graph and submitting: the id still names the entry
    the user clicked; once that entry is gone the id is refused, never applied to its neighbour (#119668)."""
    path = memories(home, "MEMORY.md", "alpha note", "beta note", "gamma note")
    clicked = backend.memory_ids()["beta note"]
    memories(home, "MEMORY.md", "beta note", "gamma note")
    params = {"id": clicked, "content": "beta rewritten"} if op == "edit" else {"id": clicked}
    backend.ok(f"learning.{op}", params)
    assert entries(path) == (["beta rewritten", "gamma note"] if op == "edit" else ["gamma note"])
    refused = backend.error(f"learning.{op}", params)
    assert refused["data"]["kind"] == "conflict" and "stale" in refused["message"]
    assert entries(path) == (["beta rewritten", "gamma note"] if op == "edit" else ["gamma note"])


def test_an_id_from_an_older_graph_resolves_by_position(home: Path, backend: Backend) -> None:
    memories(home, "MEMORY.md", "alpha note", "beta note")
    user = memories(home, "USER.md", "user one", "user two")
    backend.ok("learning.edit", {"id": "memory:profile:3", "content": "user two rewritten"})
    assert entries(user) == ["user one", "user two rewritten"]
    assert backend.error("learning.delete", {"id": "memory:memory:3"})["data"]["kind"] == "conflict"
    assert backend.error("learning.delete", {"id": "memory:profile:9"})["data"]["kind"] == "not_found"


def test_a_memory_the_agent_stored_after_the_graph_was_drawn_is_kept(home: Path, backend: Backend) -> None:
    path = memories(home, "MEMORY.md", "alpha note", "beta note")
    ids = backend.memory_ids()
    context = ToolContext(home=Home.at(home), cwd=home, environ={},
                          config=ConfigStore(home).load(lookup=lambda _name: None),
                          session_id="journey-test", platform="cli", state=ConversationState())
    assert json.loads(memory_tool({"target": "memory", "operations": [{"action": "add", "content": "gamma note"}]},
                                  context))["success"]
    backend.ok("learning.delete", {"id": ids["alpha note"]})
    assert entries(path) == ["beta note", "gamma note"]
    backend.ok("learning.edit", {"id": ids["beta note"], "content": "beta rewritten"})
    assert entries(path) == ["beta rewritten", "gamma note"]


def test_an_edit_over_the_memory_limit_is_refused_and_a_delete_never_is(home: Path, backend: Backend) -> None:
    user = memories(home, "USER.md", "user profile note")
    refused = backend.error("learning.edit", {"id": backend.memory_ids()["user profile note"], "content": "x" * 5000})
    assert "Shorten" in refused["message"] and refused["data"]["kind"] == "conflict"
    assert user.read_text(encoding="utf-8") == "user profile note"
    # A file already over its total (a lowered limit, well-formed hand edits) gets back under by deleting.
    memories(home, "USER.md", *(f"entry {i} " + "y" * 500 for i in range(4)))
    backend.ok("learning.delete", {"id": backend.memory_ids()["entry 2 " + "y" * 72 + "…"]})
    assert len(entries(user)) == 3


def test_drift_refuses_an_edit_with_a_snapshot_and_lets_a_delete_prune(home: Path, backend: Backend) -> None:
    """Free text appended without delimiters (one entry past the whole store's limit): an edit is refused
    and the file snapshotted, untouched; a delete that keeps that entry goes through (#133028)."""
    raw = "alpha note\n§\nbeta note\n\n## Vendor Master\n" + "x" * 2300 + "\n"
    path = home / "memories" / "MEMORY.md"
    path.parent.mkdir(parents=True)
    path.write_text(raw, encoding="utf-8")
    alpha = backend.memory_ids()["alpha note"]
    refused = backend.error("learning.edit", {"id": alpha, "content": "alpha rewritten"})
    assert refused["message"].startswith("Refusing to write MEMORY.md: it holds an entry larger than")
    assert path.read_text(encoding="utf-8") == raw
    (snapshot,) = path.parent.glob("MEMORY.md.bak.*")
    assert snapshot.read_text(encoding="utf-8") == raw
    backend.ok("learning.delete", {"id": alpha})
    assert path.read_text(encoding="utf-8") == raw.strip().split("\n§\n", 1)[1]


def test_an_unreadable_memory_file_is_refused_unchanged(home: Path, backend: Backend) -> None:
    path = memories(home, "MEMORY.md", "alpha note", "beta")
    alpha = backend.memory_ids()["alpha note"]
    path.write_bytes(b"alpha note\n\xc3\x28\n\xc2\xa7\nbeta")
    refused = backend.error("learning.delete", {"id": alpha})
    assert "could not be read" in refused["message"]
    assert path.read_bytes() == b"alpha note\n\xc3\x28\n\xc2\xa7\nbeta"


def test_bad_ids_and_empty_edits_are_invalid(home: Path, backend: Backend) -> None:
    memories(home, "MEMORY.md", "alpha note")
    assert backend.error("learning.edit", {"id": "memory:nope:0", "content": ""})["data"]["kind"] == "invalid_params"
    assert backend.error("learning.delete", {"id": "memory:memory:x"})["data"]["kind"] == "invalid_params"
    empty = backend.error("learning.edit", {"id": backend.memory_ids()["alpha note"], "content": "  \n"})
    assert empty["data"]["kind"] == "invalid_params" and "use delete" in empty["message"]


# --- one skill -------------------------------------------------------------------------------------


def test_a_skill_is_read_and_rewritten_through_its_revision(home: Path, backend: Backend) -> None:
    path = skill(home / "skills", "coding/my-skill", "my-skill", body="Body.\n")
    usage(home, {"my-skill": {"created_by": "agent"}})
    detail = backend.ok("learning.node", {"id": "my-skill"})
    assert detail["kind"] == "skill" and detail["content"] == path.read_text(encoding="utf-8") and detail["revision"]
    updated = detail["content"] + "More.\n"
    assert backend.ok("learning.edit", {"id": "my-skill", "content": updated, "revision": detail["revision"]})[
        "message"] == "updated 'my-skill'"
    assert path.read_text(encoding="utf-8") == updated
    stale = backend.error("learning.edit",
                          {"id": "my-skill", "content": updated + "x\n", "revision": detail["revision"]})
    assert stale["data"]["kind"] == "conflict"
    assert backend.error("learning.node", {"id": "ghost"})["data"]["kind"] == "not_found"


def test_a_pinned_skill_is_not_archived_and_an_unpinned_one_is(home: Path, tmp_path: Path) -> None:
    skill(home / "skills", "coding/kept", "kept")
    skill(home / "skills", "coding/gone", "gone")
    usage(home, {"kept": {"created_by": "agent", "pinned": True}, "gone": {"created_by": "agent"}})
    first = Backend(home)
    try:
        refused = first.error("learning.delete", {"id": "kept"})
        assert "pinned" in refused["message"] and (home / "skills" / "coding" / "kept" / "SKILL.md").exists()
        assert first.ok("learning.delete", {"id": "gone"})["message"] == (
            "archived 'gone' — restore with: hermes curator restore gone")
        assert not (home / "skills" / "coding" / "gone").exists()
        assert list((home / "skills" / ".archive").rglob("SKILL.md"))
    finally:
        first.close()
    second = Backend(home)
    try:
        assert {n["id"] for n in second.graph()["nodes"]} == {"kept"}
    finally:
        second.close()
