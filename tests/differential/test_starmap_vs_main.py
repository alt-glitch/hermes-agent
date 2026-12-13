"""The learning graph against main's: one home built from files, read by main's
`agent.learning_graph.build_learning_graph` (what `GET /api/learning/graph` returns) and by this tree's
`learning.graph` over a real backend, compared node by node.

Shapes differ on purpose and are mapped before comparing: this wire sends nodes as a tagged union
(`skill` carries no label, it is the id; `memory` carries its source and none of the constant fields
main fills in: category `memory`, useCount 0, state `active`, createdBy `memory`, pinned false) and
`stats.top_categories` as objects where main sends `[category, count]` pairs. Orders that follow the
directory walk (main's `rglob` order is the filesystem's; this tree walks in path order) are compared
as sets: node order, edge order, and the order of equal counts among clusters.
"""

import itertools
import json
import os
from collections import Counter
from pathlib import Path
from typing import Any

from tests.differential.baseline import requires_baseline, run_baseline
from tests.integration.test_rpc_starmap import Backend, memories, skill, usage

REPO = Path(__file__).resolve().parents[2]

MAIN_GRAPH = """
import json, sys
from agent.learning_graph import build_learning_graph
print(json.dumps(build_learning_graph()))
"""


def build_home(home: Path, external: Path) -> None:
    skills = home / "skills"
    skill(skills, "research/arxiv-digest", "arxiv-digest",
          extra="category: research\nrelated_skills: [paper-notes, ghost, arxiv-digest]\n")
    skill(skills, "research/paper-notes", "paper-notes", extra="related_skills: '[arxiv-digest, docker-ops]'\n")
    skill(skills, "devops/docker-ops", "docker-ops",
          extra="metadata:\n  hermes:\n    category: infra\n    related_skills: [paper-notes]\n")
    skill(skills, "devops/kube-tune", "kube-tune")
    skill(skills, "solo", "solo-skill")
    skill(skills, "notes/hand-written", "hand-written")
    skill(skills, ".hermes-dist/docker-ops.old-1", "docker-ops-old")
    skill(skills, "note-taking/obsidian", "obsidian")   # a bundled skill's name
    skill(external, "mounted", "mounted")
    (skills / "mounted").symlink_to(external / "mounted", target_is_directory=True)
    (home / "config.yaml").write_text(f"skills:\n  external_dirs: [{external}]\n", encoding="utf-8")
    usage(home, {
        "arxiv-digest": {"created_by": "agent", "last_used_at": "2026-10-02T08:00:00+00:00", "use_count": 5},
        "paper-notes": {"created_by": "learn", "created_at": "2026-09-01T12:30:00"},
        "docker-ops": {"use_count": 2, "last_activity_at": 1_790_000_000, "pinned": True},
        "kube-tune": {"created_by": "agent", "state": "stale"},
        "solo-skill": {"use_count": "3"},
        "hand-written": {"created_by": "user"},
        "docker-ops-old": {"created_by": "agent"},
        "obsidian": {"use_count": 7},
        "mounted": {"use_count": 4, "created_by": "agent"},
    })
    for path in skills.rglob("SKILL.md"):
        os.utime(path, (1_780_000_000, 1_780_000_000))
    mem = memories(home, "MEMORY.md", "# Project uses arxiv digests for paper notes\nmore detail",
                   "Deploys go through docker and kube", "z" * 120, "nothing in common here",
                   encoding="utf-8-sig")
    user = memories(home, "USER.md", "User prefers concise docker answers", "Likes research digests")
    os.utime(mem, (1_800_000_000, 1_800_000_000))
    os.utime(user, (1_800_000_500, 1_800_000_500))


def main_shape(node: dict[str, Any]) -> dict[str, Any]:
    """This wire's node in main's record shape."""
    if node["kind"] == "memory":
        return {"id": node["id"], "label": node["label"], "kind": "memory", "memorySource": node["source"],
                "timestamp": node["timestamp"], "category": "memory", "useCount": 0, "state": "active",
                "createdBy": "memory", "pinned": False}
    return {"id": node["id"], "label": node["id"], "kind": "skill", "timestamp": node["timestamp"],
            "category": node["category"], "useCount": node["use_count"], "state": node["state"],
            "createdBy": node["created_by"], "pinned": node["pinned"]}


def counts_descend(pairs: list[tuple[str, int]]) -> bool:
    return all(a[1] >= b[1] for a, b in itertools.pairwise(pairs))


@requires_baseline
def test_the_learning_graph_matches_main_s(tmp_path: Path) -> None:
    home = tmp_path / "home"
    build_home(home, tmp_path / "external")
    main = run_baseline(MAIN_GRAPH, None, home=str(home))
    backend = Backend(home, REPO / "skills")
    try:
        ours = backend.graph()
    finally:
        backend.close()

    assert {n["id"]: n for n in map(main_shape, ours["nodes"])} == {n["id"]: n for n in main["nodes"]}
    assert len(ours["nodes"]) == len(main["nodes"]) == 11
    assert [n["id"] for n in ours["nodes"] if n["kind"] == "memory"] == [
        n["id"] for n in main["nodes"] if n["kind"] == "memory"]
    assert Counter((e["source"], e["target"]) for e in ours["edges"]) == Counter(
        (e["source"], e["target"]) for e in main["edges"])
    assert ours["memory"] == main["memory"]
    ours_clusters = [(c["category"], c["count"]) for c in ours["clusters"]]
    main_clusters = [(c["category"], c["count"]) for c in main["clusters"]]
    assert Counter(ours_clusters) == Counter(main_clusters) and counts_descend(ours_clusters)
    ours_stats = {**ours["stats"], "top_categories": sorted((c["category"], c["count"])
                                                            for c in ours["stats"]["top_categories"])}
    main_stats = {**main["stats"], "top_categories": sorted(tuple(pair) for pair in main["stats"]["top_categories"])}
    assert ours_stats == main_stats
    (tmp_path / "graphs.json").write_text(json.dumps({"main": main, "ours": ours}, indent=1), encoding="utf-8")


@requires_baseline
def test_an_empty_home_matches_main_s(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    main = run_baseline(MAIN_GRAPH, None, home=str(home))
    backend = Backend(home, REPO / "skills")
    try:
        ours = backend.graph()
    finally:
        backend.close()
    assert (ours["nodes"], ours["edges"], ours["memory"], ours["clusters"]) == ([], [], [], [])
    assert (main["nodes"], main["edges"], main["memory"], main["clusters"]) == ([], [], [], [])
    assert {**ours["stats"], "top_categories": []} == {**main["stats"], "top_categories": []}
