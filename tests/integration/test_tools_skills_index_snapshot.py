"""The skills index's on-disk record cache, `<home>/.skills_prompt_snapshot.json`, on real files:
a second session open takes the parsed records from it and leaves it alone, a file changed this
moment is parsed and not stored, and any file the cache did not write (missing, `main`'s v5,
damaged, a directory) only costs a rebuild. Cache correctness under edit sequences is
tests/property/test_tools_skills_index_snapshot.py."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.tools.knowledge.skills.index import render_index

REPO = Path(__file__).resolve().parents[2]
TOOLS = frozenset({"skills_list", "skill_view", "skill_manage", "terminal"})
SNAPSHOT = ".skills_prompt_snapshot.json"


def _home(root: Path, config: str = "") -> Path:
    home = root / "home"
    home.mkdir()
    (home / "config.yaml").write_text("model:\n  provider: custom\n  default: fake-model\n" + config)
    return home


def _render(home: Path) -> str:
    environ = {"HOME": str(home.parent)}
    config = ConfigStore(home).load(lookup=environ.get)
    return render_index(Home.at(home), config, environ, cwd=home.parent, platform="cli", tool_names=TOOLS,
                        toolsets=frozenset({"skills", "terminal"}), oneshot=False)


def _uncached(home: Path) -> str:
    (home / SNAPSHOT).unlink(missing_ok=True)
    return _render(home)


def _rows(home: Path) -> dict:
    path = home / SNAPSHOT
    return json.loads(path.read_text())["files"] if path.exists() else {}


def _skill(home: Path, rel: str, description: str) -> Path:
    md = home / "skills" / rel / "SKILL.md"
    md.parent.mkdir(parents=True, exist_ok=True)
    md.write_text(f"---\nname: {rel.rsplit('/', 1)[-1]}\ndescription: {description}\n---\n# T\nBody.\n")
    return md


def test_second_open_reads_records_from_the_snapshot_and_leaves_it_alone(tmp_path: Path) -> None:
    """The repository's bundled skills (files long settled) as an external dir: every one is stored."""
    bundled = REPO / "skills"
    newest = max(max(st.st_mtime_ns, st.st_ctime_ns) for st in (p.stat() for p in bundled.rglob("SKILL.md")))
    assert newest < time.time_ns() - 3_000_000_000, "the checkout's skills were written moments ago"
    home = _home(tmp_path, f"skills:\n  external_dirs: [{bundled}]\n")
    (home / SNAPSHOT).write_text('{"version": 5, "manifest": {}, "skills": []}')  # main's, replaced
    first = _render(home)
    data = json.loads((home / SNAPSHOT).read_text())
    assert data["version"] != 5 and len(data["files"]) == len(list(bundled.rglob("SKILL.md")))
    before = (home / SNAPSHOT).stat()
    assert _render(home) == first
    after = (home / SNAPSHOT).stat()
    assert (after.st_ino, after.st_mtime_ns) == (before.st_ino, before.st_mtime_ns)
    # A row whose stamp still matches is used as is: the SKILL.md is not read again.
    obsidian = str(bundled / "note-taking" / "obsidian" / "SKILL.md")
    data["files"][obsidian]["record"]["description"] = "From the snapshot."
    (home / SNAPSHOT).write_text(json.dumps(data))
    assert "- obsidian: From the snapshot." in _render(home)
    assert _uncached(home) == first


def test_a_file_changed_this_moment_is_parsed_and_not_stored(tmp_path: Path) -> None:
    home = _home(tmp_path)
    md = _skill(home, "devops/alpha", "First words.")
    _skill(home, "devops/beta", "Other skill.")
    assert "- alpha: First words." in _render(home)
    assert _rows(home) == {}
    # Same size, same timestamp tick: only the content tells the two apart.
    md.write_text(md.read_text().replace("First words.", "Fresh words."))
    assert "- alpha: Fresh words." in _render(home)


@pytest.mark.parametrize("content", [
    b'{"version": 5, "manifest": {}, "skills": [], "category_descriptions": {}}',
    b"\xff\xfe\x00garbage",
    b"",
    b"[1, 2]",
    b'{"version": "hermes-skill-records/1", "files": []}',
    b'{"version": "hermes-skill-records/1", "files": {"/nowhere/SKILL.md": 7}}',
], ids=["main-v5", "binary", "empty", "list", "files-not-object", "row-not-object"])
def test_a_snapshot_this_code_did_not_write_is_rebuilt(tmp_path: Path, content: bytes) -> None:
    """Rebuilt, not repaired: with nothing settled to store, the foreign file is left as it was."""
    home = _home(tmp_path)
    _skill(home, "devops/alpha", "First words.")
    reference = _uncached(home)
    (home / SNAPSHOT).write_bytes(content)
    assert _render(home) == reference
    assert _render(home) == reference


def test_a_matching_row_of_the_wrong_shape_is_reparsed(tmp_path: Path) -> None:
    home = _home(tmp_path)
    md = _skill(home, "devops/alpha", "First words.")
    reference = _uncached(home)
    st = md.stat()
    stamp = [st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns]
    (home / SNAPSHOT).write_text(json.dumps({"version": "hermes-skill-records/1", "files": {
        str(md): {"stat": stamp, "record": {"name": 5, "description": None}}}}))
    assert _render(home) == reference


def test_an_unwritable_snapshot_path_still_renders(tmp_path: Path) -> None:
    home = _home(tmp_path)
    _skill(home, "devops/alpha", "First words.")
    reference = _uncached(home)
    (home / SNAPSHOT).mkdir()
    assert _render(home) == reference
    os.rmdir(home / SNAPSHOT)


def test_a_home_without_skills_gets_no_snapshot(tmp_path: Path) -> None:
    home = _home(tmp_path)
    assert _render(home) == ""
    assert not (home / SNAPSHOT).exists()
