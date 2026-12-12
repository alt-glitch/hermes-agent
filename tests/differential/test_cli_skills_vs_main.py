"""`hermes skills` read-only forms, differential: generated skill trees through the original code
and through new code.

Each seed builds the same home twice (one per tree): skills in nested categories, external and
create_dir roots, duplicate names, platform-gated skills, names that collide with built-in slash
commands, wide and long names that force the table to wrap, a bundled manifest, a hub lock and
disabled lists. Both trees run the same argv at the same console width; stdout, stderr, exit code
and the files each writes under `skills/` must be identical.
"""

import json
import os
import random
import subprocess
import sys
from pathlib import Path

import pytest
from main_tree import CHECKOUT, environment, hermes, requires_main

NEW = Path(sys.executable).parent / "hermes"
pytestmark = requires_main

NAMES = ["foo", "bar", "debug", "plan", "Review_Tool", "google-workspace", "test-driven-development",
         "songwriting-and-ai-music", "a-really-quite-extraordinarily-long-skill-name-for-wrapping", "宽字符技能",
         "x", "memory graph", "hermes-agent"]
CATEGORIES = [None, None, "dev", "software-development", "productivity", "media/video", "研究"]
WIDTHS = ["100", "80", "60", "45", "30", None]


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def skill_md(rng: random.Random, name: str, dirname: str) -> str:
    head = [] if name == dirname and rng.random() < 0.3 else [f"name: {json.dumps(name, ensure_ascii=False)}"]
    head.append(f"description: {rng.choice(['Does a thing', 'Longer description of what this skill does'])}")
    if rng.random() < 0.15:
        head.append(f"platforms: [{rng.choice(['macos', 'linux', 'windows'])}]")
    return "---\n" + "\n".join(head) + "\n---\n\n# Title\n\nBody text.\n"


def build(rng: random.Random, home: Path) -> None:
    roots = {"local": home / "skills", "ext": home / "ext", "made": home / "made"}
    placed: list[str] = []
    for _ in range(rng.randint(0, 9)):
        name = rng.choice(NAMES)
        root = rng.choice(["local", "local", "local", "ext", "made"])
        category = rng.choice(CATEGORIES)
        dirname = name if rng.random() < 0.85 else name.lower().replace(" ", "-") + "-dir"
        rel = f"{category}/{dirname}" if category else dirname
        write(roots[root] / rel / "SKILL.md", skill_md(rng, name, dirname))
        placed.append(name)
    skills_cfg: dict[str, object] = {}
    if rng.random() < 0.4:
        skills_cfg["external_dirs"] = ["ext"]
    if rng.random() < 0.3:
        skills_cfg["create_dir"] = "made"
    if placed and rng.random() < 0.4:
        skills_cfg["disabled"] = rng.sample(placed, rng.randint(1, len(placed)))
    if placed and rng.random() < 0.2:
        skills_cfg["platform_disabled"] = {"telegram": [rng.choice(placed)]}
    if skills_cfg:
        write(home / "config.yaml", json.dumps({"skills": skills_cfg}, ensure_ascii=False) + "\n")
    if placed and rng.random() < 0.4:
        write(home / "skills" / ".bundled_manifest", "".join(f"{n}:abc\n" for n in rng.sample(placed, 1)))
    if placed and rng.random() < 0.4:
        name = rng.choice(placed)
        entry = {"source": rng.choice(["github", "official", "skills-sh"]),
                 "trust_level": rng.choice(["trusted", "community", "builtin"])}
        write(home / "skills" / ".hub" / "lock.json", json.dumps({"version": 1, "installed": {name: entry}}))


def argv_for(rng: random.Random) -> list[str]:
    return rng.choice([["skills", "list"], ["skills", "list"], ["skills", "list", "--enabled-only"],
                       ["skills", "list", "--source", rng.choice(["hub", "builtin", "local", "all"])]])


def case_env(rng: random.Random, case: Path) -> dict[str, str]:
    env = {"NO_COLOR": "1", "TERM": "dumb", "LC_ALL": "C.UTF-8", "TZ": "UTC", "PATH": "/usr/bin:/bin",
           "HOME": str(case / "u"), "HERMES_HOME": str(case / "h")}
    if (width := rng.choice(WIDTHS)) is not None:
        env["COLUMNS"] = width
    if rng.random() < 0.2:
        env["HERMES_PLATFORM"] = "telegram"
    return env


def run(argv: list[str], env: dict[str, str], new: bool) -> tuple[str, str, int]:
    if new:
        command, cwd, env = [str(NEW), *argv], Path(__file__).resolve().parents[2], dict(env)
    else:
        base = environment()
        command, cwd = [str(hermes()), *argv], CHECKOUT
        env = dict(env, **{k: base[k] for k in ("PYTHONPATH", "__HERMES_ACTIVATED", "HERMES_RUNTIME_DIR")})
    done = subprocess.run(command, env=env, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          timeout=120, check=False)
    return done.stdout, done.stderr, done.returncode


def tree(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() if p.is_file() else b"/" for p in sorted(root.rglob("*"))}


@pytest.mark.parametrize("seed", range(int(os.environ.get("SKILLS_DIFF_CASES", "40"))))
def test_skills_list_matches_original(seed: int, tmp_path: Path) -> None:
    outputs, trees = [], []
    for new in (True, False):
        rng = random.Random(seed)
        case = tmp_path / ("new" if new else "old")
        (case / "u").mkdir(parents=True)
        (case / "h").mkdir()
        build(rng, case / "h")
        argv, env = argv_for(rng), case_env(rng, case)
        outputs.append(run(argv, env, new))
        trees.append(tree(case / "h" / "skills") if (case / "h" / "skills").exists() else {})
    assert outputs[0] == outputs[1]
    assert trees[0] == trees[1]


STOCK = {"alpha": "dev/alpha", "beta": "beta", "gamma": "media/gamma", "plan": "productivity/plan"}
EDITS = ["same", "same", "text", "added", "removed", "binary", "long-line", "gone"]


def build_bundled(rng: random.Random, case: Path) -> None:
    """A stock bundle and the home's copies of it, some edited, with the manifest a sync writes."""
    from hermes.tools.knowledge.skills.sync import tree_hash

    bundled, skills = case / "bundled", case / "h" / "skills"
    lines = []
    for name, rel in STOCK.items():
        stock = bundled / rel
        write(stock / "SKILL.md", f"---\nname: {name}\ndescription: d\n---\n\nline one\nline two\n")
        write(stock / "references" / "notes.md", "a note\n")
        (stock / "assets").mkdir(parents=True, exist_ok=True)
        (stock / "assets" / "blob.bin").write_bytes(b"\x00\x01")
        lines.append(f"{name}:{tree_hash(stock)}\n")
        edit = rng.choice(EDITS)
        if edit == "gone":
            continue
        mine = skills / rel
        for path in stock.rglob("*"):
            if path.is_file():
                (mine / path.relative_to(stock)).parent.mkdir(parents=True, exist_ok=True)
                (mine / path.relative_to(stock)).write_bytes(path.read_bytes())
        if edit == "text":
            write(mine / "SKILL.md", f"---\nname: {name}\ndescription: mine\n---\n\nline one\nline 2\nmore\n")
        elif edit == "added":
            write(mine / "scripts" / "run.sh", "echo hi\n")
        elif edit == "removed":
            (mine / "references" / "notes.md").unlink()
        elif edit == "binary":
            (mine / "assets" / "blob.bin").write_bytes(b"\x00\x02")
        elif edit == "long-line":
            write(mine / "references" / "notes.md", "a note that runs on " + "and on " * 20 + "\n")
    if rng.random() < 0.9:
        write(skills / ".bundled_manifest", "".join(sorted(lines)))
    taps = rng.choice([None, [], [{"repo": "owner/repo", "path": "skills/"}, {"name": "named"}, {"path": "x/"}]])
    if taps is not None:
        write(skills / ".hub" / "taps.json", json.dumps({"taps": taps}))


def files(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


@pytest.mark.parametrize("seed", range(int(os.environ.get("SKILLS_DIFF_CASES", "40"))))
def test_skills_read_forms_match_original(seed: int, tmp_path: Path) -> None:
    outputs, trees = [], []
    for new in (True, False):
        rng = random.Random(50_000 + seed)
        case = tmp_path / ("new" if new else "old")
        (case / "u").mkdir(parents=True)
        (case / "h").mkdir()
        build_bundled(rng, case)
        argv = rng.choice([["skills"], ["skills", "list-modified"], ["skills", "list-modified", "--json"],
                           ["skills", "tap", "list"], ["skills", "diff", rng.choice([*STOCK, "nope"])],
                           ["skills", "diff", rng.choice(list(STOCK))]])
        env = dict(case_env(rng, case), HERMES_BUNDLED_SKILLS=str(case / "bundled"))
        out, err, code = run(argv, env, new)
        outputs.append((out.replace(str(case), "<case>"), err.replace(str(case), "<case>"), code))
        trees.append(files(case / "h" / "skills") if (case / "h" / "skills").exists() else {})
    assert outputs[0] == outputs[1]
    assert trees[0] == trees[1]


@pytest.mark.parametrize(("config", "offered"), [
    ({"platform_toolsets": {"telegram": ["kanban"], "cli": ["file"]}}, True),
    ({"platform_toolsets": {"telegram": ["kanban"]}, "agent": {"disabled_toolsets": ["kanban"]}}, False),
    ({"platform_toolsets": {"cli": ["file"]}}, False),
    ({"toolsets": ["kanban"]}, True),
])
def test_kanban_skill_follows_the_profiles_saved_toolsets(tmp_path: Path, config: dict, offered: bool) -> None:
    outputs = []
    for new in (False, True):
        case = tmp_path / ("new" if new else "old")
        (case / "u").mkdir(parents=True)
        write(case / "h/config.yaml", json.dumps(config))
        write(case / "h/skills/demo/SKILL.md", "---\nname: demo\ndescription: Demo\nenvironments: [kanban]\n---\n")
        env = case_env(random.Random(4), case)
        outputs.append(run(["skills", "list"], env, new))
    assert ("demo" in outputs[0][0]) is offered
    assert outputs[0] == outputs[1]
