"""`hermes journey`, `hermes journey list`, `hermes journey delete` and `hermes journey edit` (and the aliases
`learning`, `memory-graph`), run by both executables on generated homes.

The home holds learned skills in three categories (agent-made, taught with /learn, used by hand, pinned, linked
by `related_skills`), skills that are not learned (made by the user and never used, mounted from an external
skills dir and used) and memory entries in MEMORY.md and USER.md, each on a day of its own, with fixed
timestamps, so every row, marker and colour is decided by the data. No two categories, rows or days tie:
`main` walks the skills folder in the filesystem's order (the rewrite in path order), which only shows where
`main` breaks a tie by the order it met the nodes. For the same reason `--json`'s node and edge lists are
compared as sets of entries, each entry with its keys in order.

Steps run on both sides one after another on a copy of the home; every step's stdout, stderr and exit code must
be equal, and so must the memory files and the skill folders afterwards. A step that rewrites a memory file dates
its entries "now", and the two sides write it seconds apart, so no listing follows the edits.
"""

import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

import pytest
from cli_pair import Ran, run
from main_tree import requires_main

pytestmark = requires_main

BASE = 1_765_000_000          # 6 Dec 2025, the SKILL.md files' mtime
DAY = 86_400

SKILLS = {
    # folder: (name, extra frontmatter, usage record)
    "devops/deploy-k8s": ("deploy-k8s", "related_skills: [git-flow, ci-runner]\n",
                          {"created_by": "agent", "use_count": 4, "last_used_at": "2025-11-02T10:00:00+00:00",
                           "pinned": True}),
    "devops/git-flow": ("git-flow", "", {"created_by": "agent", "use_count": 1,
                                         "created_at": "2025-10-20T10:00:00+00:00"}),
    "devops/ci-runner": ("ci-runner", "", {"created_by": "agent", "created_at": "2025-11-20T10:00:00+00:00"}),
    "research/arxiv-digest": ("arxiv-digest", "metadata:\n  hermes:\n    category: papers\n",
                              {"created_by": "learn", "created_at": "2025-11-15T10:00:00+00:00"}),
    "research/paper-notes": ("paper-notes", "category: papers\n",
                             {"created_by": "agent", "use_count": 3, "last_used_at": "2025-11-25T10:00:00+00:00"}),
    "misc/handmade": ("handmade", "", {"use_count": 2, "last_used_at": "2025-12-01T10:00:00+00:00"}),
    "misc/unused": ("unused", "", {"created_by": "user"}),
}
MEMORY = ["User deploys with deploy-k8s on Fridays", "Prefers short answers about git-flow and ci runs",
          "A very long memory line that goes on and on about arxiv papers and digest preferences beyond eighty "
          "characters in total"]
USER = ["Name is Sam", "Works in research on paper notes"]


def _skill(root: Path, folder: str, name: str, extra: str = "") -> None:
    path = root / folder / "SKILL.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"---\nname: {name}\ndescription: The {name} skill.\n{extra}---\n\nBody of {name}.\n")
    os.utime(path, (BASE, BASE))


def learned(home: Path) -> None:
    skills = home / "skills"
    for folder, (name, extra, _record) in SKILLS.items():
        _skill(skills, folder, name, extra)
    records = {name: record for name, _extra, record in SKILLS.values()}
    # A used skill mounted from an external skills dir: configured, not learned (main #108032).
    outside = home.parent / "mounted"
    _skill(outside, "tools/mounted-tool", "mounted-tool")
    (home / "config.yaml").write_text(f"skills:\n  external_dirs:\n    - {outside}\n")
    records["mounted-tool"] = {"use_count": 9, "last_used_at": "2025-11-10T10:00:00+00:00"}
    (skills / ".usage.json").write_text(json.dumps(records, indent=2))
    memories = home / "memories"
    memories.mkdir()
    for name, entries, day in (("MEMORY.md", MEMORY, 3), ("USER.md", USER, 9)):
        (memories / name).write_text("\n§\n".join(entries))
        os.utime(memories / name, (BASE + day * DAY, BASE + day * DAY))


def marked_up(home: Path) -> None:
    """A memory whose first line reads as Rich markup."""
    learned(home)
    user = home / "memories" / "USER.md"
    stamp = user.stat().st_mtime
    user.write_text("Note [/x] ends and [bold]this[/bold] is plain")
    os.utime(user, (stamp, stamp))


def empty(_home: Path) -> None:
    pass




def _memory_id(source: str, index: int, entry: str) -> str:
    """A memory node's id: `memory:<source>:<index among all entries>:<digest of the entry>`."""
    return f"memory:{source}:{index}:{hashlib.sha256(entry.strip().encode()).hexdigest()[:12]}"


M0, M1, U3 = _memory_id("memory", 0, MEMORY[0]), _memory_id("memory", 1, MEMORY[1]), _memory_id("profile", 3, USER[0])

EDITOR = Path(__file__).with_name("journey_editor.py")

VIEWS = ["--no-color --width 90 --height 30", "--no-color --width 60 --height 14", "--no-color --width 200",
         "--reveal 0.5 --no-color --width 80", "--reveal 1 --no-color", "--force-color --width 70 --height 20",
         "learning --no-color --width 72", "memory-graph --no-color --height 12", "list --no-color",
         "list --force-color", "--play --fps 60 --no-color --width 80"]
CASES = {
    # (home, steps; a step is a command line after `hermes journey`, `<<text` for stdin, `EDITOR=mode` first)
    "views": (learned, VIEWS),
    "empty": (empty, ["--no-color", "list --no-color", "delete git-flow -y", "edit git-flow"]),
    "delete": (learned, ["delete handmade -y", "delete nope -y", "delete deploy-k8s -y", f"delete {M1} <<n",
                         f"delete {M1}", f"delete {M1} <<y", f"delete {M1} -y", "delete memory:memory:0:000000000000",
                         "delete memory:nowhere:1 -y", "delete memory:profile:x -y", "delete memory:profile:4 -y",
                         "delete memory:profile:9 -y", "delete memory:profile:3 -y", "list --no-color",
                         "--no-color --width 90"]),
    "edit": (learned, [f"EDITOR=append edit {M0}", f"EDITOR=same edit {U3}", f"EDITOR=bom edit {U3}",
                       f"EDITOR=empty edit {M1}", "EDITOR=append edit ci-runner", "EDITOR=same edit handmade",
                       "EDITOR=plain edit handmade", "EDITOR=append edit nope", "EDITOR=missing edit git-flow",
                       f"EDITOR=append edit {M0}"]),
}


def _state(home: Path) -> tuple[dict[str, str], list[str]]:
    memories = {p.name: p.read_text(encoding="utf-8") for p in sorted((home / "memories").glob("*.md"))} \
        if (home / "memories").is_dir() else {}
    skills = home / "skills"
    folders = sorted(p.parent.relative_to(skills).as_posix() for p in skills.rglob("SKILL.md")) \
        if skills.is_dir() else []
    return memories, folders


def _side(tmp_path: Path, side: str, seed: Path, steps: list[str], name: str = "") -> tuple[list[Ran], object]:
    root = tmp_path / (name or side)
    root.mkdir()
    shutil.copytree(seed / "h", root / "h", symlinks=True)
    if (seed / "mounted").is_dir():
        shutil.copytree(seed / "mounted", root / "mounted")
        config = root / "h" / "config.yaml"
        config.write_text(config.read_text().replace(str(seed / "mounted"), str(root / "mounted")))
    ran = []
    for step in steps:
        line, marker, stdin = step.partition(" <<")
        environ = {"COLUMNS": "100"}
        if line.startswith("EDITOR="):
            mode, _, line = line.removeprefix("EDITOR=").partition(" ")
            environ["EDITOR"] = "/nonexistent/editor" if mode == "missing" else f"{sys.executable} {EDITOR} {mode}"
        ran.append(run(side, ["journey", *line.split()], root, environ, stdin=stdin if marker else None))
    return ran, _state(root / "h")


def _seed(tmp_path: Path, build: object) -> Path:
    seed = tmp_path / "seed"
    (seed / "h").mkdir(parents=True)
    assert callable(build)
    build(seed / "h")
    return seed


@pytest.mark.parametrize("case", list(CASES))
def test_journey_matches_main(tmp_path: Path, case: str) -> None:
    build, steps = CASES[case]
    seed = _seed(tmp_path, build)
    main_ran, main_state = _side(tmp_path, "main", seed, steps)
    new_ran, new_state = _side(tmp_path, "new", seed, steps)
    for step, old, new in zip(steps, main_ran, new_ran, strict=True):
        assert new == old, f"hermes journey {step}"
    assert new_state == main_state


def _entries(document: str) -> dict[str, object]:
    """The `--json` document with its node and edge lists as sorted lists of entries (keys kept in order)."""
    data = json.loads(document)
    for key in ("nodes", "edges"):
        data[key] = sorted(json.dumps(entry) for entry in data[key])
    return data


@pytest.mark.parametrize("build", [learned, empty])
def test_journey_json_matches_main(tmp_path: Path, build: object) -> None:
    seed = _seed(tmp_path, build)
    (old,), _ = _side(tmp_path, "main", seed, ["--json"])
    (new,), _ = _side(tmp_path, "new", seed, ["--json"])
    assert (new.err, new.code) == (old.err, old.code) == ("", 0)
    assert _entries(new.out) == _entries(old.out)
    assert new.out.splitlines()[:2] == old.out.splitlines()[:2]


def test_markup_in_a_label_prints_as_written(tmp_path: Path) -> None:
    """A memory whose first line looks like Rich markup: `main`'s `journey list` reads it as markup and stops
    with a MarkupError traceback at a closing tag that closes nothing; this tree prints the text as written
    (contracts/intended/REASONS.md). The timeline view, which never reads labels as markup, is equal."""
    seed = _seed(tmp_path, marked_up)
    steps = ["list --no-color", "--no-color --width 90"]
    (old_list, old_view), _ = _side(tmp_path, "main", seed, steps)
    (new_list, new_view), _ = _side(tmp_path, "new", seed, steps)
    assert new_view == old_view
    assert old_list.code == 1 and "MarkupError" in old_list.err
    assert new_list.code == 0 and new_list.err == ""
    assert "◆ Note [/x] ends and [bold]this[/bold] is plain  15 Dec 2025\n" in new_list.out


def test_reveal_zero_shows_no_rows(tmp_path: Path) -> None:
    """`--reveal 0` ("0=oldest"): `main` reads 0 as unset and draws the whole timeline; this tree draws none of
    its rows yet (contracts/intended/REASONS.md). The title, legends, dates and summary are `main`'s."""
    seed = _seed(tmp_path, learned)
    view = "--no-color --width 90 --height 30"
    (old,), _ = _side(tmp_path, "main", seed, [f"--reveal 0 {view}"])
    (full,), _ = _side(tmp_path, "main", seed, [f"--reveal 1 {view}"], name="main-full")
    (new,), _ = _side(tmp_path, "new", seed, [f"--reveal 0 {view}"])
    assert old == full
    count = len(json.loads(_side(tmp_path, "new", seed, ["--json"], name="new-json")[0][0].out)["nodes"])
    old_lines, new_lines = old.out.splitlines(), new.out.splitlines()
    assert new.code == 0 and new.err == ""
    assert f"   0/{count} revealed · 0%" in new.out and "◀ now" not in new.out and "charted signals" not in new.out
    assert "│" not in new.out
    assert new_lines[:4] == old_lines[:4] and new_lines[-2:] == old_lines[-2:]
