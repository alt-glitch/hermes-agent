"""The file tools start relative paths where the terminal is, as `main` does (harness item 51).

`main` anchors a file tool's relative path on the session's own terminal directory
(`terminal_backends/workspace_paths.py` `_authoritative_workspace_root`, 75e05d827a: "a tool looks up the calling
session's directory"), so after `cd sub` in the terminal, `read_file f.txt` opens `sub/f.txt` and `write_file g.txt`
lands beside it. One scripted `hermes -z` conversation runs through both trees; the tool results the model reads
and the files each side leaves in its working directory must be the same."""

from pathlib import Path

import pytest
from tests.differential import oneshot

pytestmark = pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine")

STEPS = [
    {"tool_calls": [{"name": "terminal", "arguments": {"command": "mkdir -p sub && cd sub && echo IN_SUB > f.txt"}}]},
    {"tool_calls": [{"name": "read_file", "arguments": {"path": "f.txt"}}]},
    {"tool_calls": [{"name": "write_file", "arguments": {"path": "g.txt", "content": "written\n"}}]},
    {"tool_calls": [{"name": "patch",
                     "arguments": {"path": "f.txt", "old_string": "IN_SUB", "new_string": "PATCHED"}}]},
    {"tool_calls": [{"name": "search_files", "arguments": {"pattern": "PATCHED", "path": "."}}]},
    {"tool_calls": [{"name": "read_file", "arguments": {"path": "../top.txt"}}]},
    {"tool_calls": [{"name": "write_file", "arguments": {"path": "../outside.txt", "content": "out\n"}}]},
    {"tool_calls": [{"name": "patch",
                     "arguments": {"path": "../outside.txt", "old_string": "out", "new_string": "OUT"}}]},
    {"tool_calls": [{"name": "terminal", "arguments": {"command": "cd .. && pwd"}}]},
    {"tool_calls": [{"name": "read_file", "arguments": {"path": "top.txt"}}]},
    {"text": "done"},
]


def prepare(work: Path) -> None:
    (work / "top.txt").write_text("TOP\n")


def results(requests: list[dict]) -> list[str]:
    """What each tool answered, in order (the last request carries them all)."""
    return [str(m["content"]) for m in requests[-1]["messages"] if m.get("role") == "tool"]


def files(work: Path) -> dict[str, str]:
    return {str(p.relative_to(work)): p.read_text() for p in sorted(work.rglob("*")) if p.is_file()}


def test_file_tools_follow_the_terminals_directory_as_main(tmp_path: Path) -> None:
    config = "approvals:\n  mode: off\n"
    main = oneshot.invoke("main", tmp_path, "go", STEPS, config, prepare)
    ours = oneshot.invoke("ours", tmp_path, "go", STEPS, config, prepare)
    assert ours[0] == main[0] == 0, (main, ours)
    mine, theirs = results(ours[2]), results(main[2])
    assert len(mine) == len(theirs) == 10
    assert "1|IN_SUB" in theirs[1] and "1|TOP" in theirs[5] and '"dedup": true' in theirs[9], theirs
    assert "OUTSIDE the active workspace" in theirs[6] and "OUTSIDE the active workspace" in theirs[7], theirs
    assert mine == theirs
    assert files(tmp_path / "ours" / "work") == files(tmp_path / "main" / "work") == {
        "outside.txt": "OUT\n", "sub/f.txt": "PATCHED\n", "sub/g.txt": "written\n", "top.txt": "TOP\n"}
