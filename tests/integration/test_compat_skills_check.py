"""`hermes skills check` on homes shaped like long-lived real ones: hub-installed skills from the
official catalog (current, changed since install, catalog stubs, not shipped here), from a network
registry, with their directory gone or an unsafe recorded path. Run through the real `hermes` against
an invented optional-skills tree (`HERMES_OPTIONAL_SKILLS`); nothing is written.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

HERMES = Path(sys.executable).parent / "hermes"
STUB = ("---\nname: stub\ndescription: d\nmetadata:\n  hermes:\n    upstream:\n      repo: someone/elsewhere\n"
        "      path: s\n---\n")


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def files(folder: Path) -> dict[str, bytes]:
    return {str(p.relative_to(folder)): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}


def bundle_hash(folder: Path) -> str:
    """The lock file's `content_hash` format: each shipped file's path (dotfiles never ship), a NUL and
    its bytes, in path order."""
    digest = hashlib.sha256()
    for path in sorted((p for p in folder.rglob("*") if p.is_file() and not p.name.startswith(".")),
                       key=lambda p: p.relative_to(folder).as_posix()):
        digest.update(path.relative_to(folder).as_posix().encode() + b"\x00" + path.read_bytes())
    return f"sha256:{digest.hexdigest()[:16]}"


def check(tmp_path: Path, *argv: str) -> subprocess.CompletedProcess[str]:
    env = {"HOME": str(tmp_path / "u"), "HERMES_HOME": str(tmp_path / "h"), "PATH": "/usr/bin:/bin", "NO_COLOR": "1",
           "COLUMNS": "100", "HERMES_OPTIONAL_SKILLS": str(tmp_path / "optional")}
    return subprocess.run([str(HERMES), "skills", "check", *argv], env=env, capture_output=True, text=True,
                          timeout=60, check=False)


def world(tmp_path: Path) -> Path:
    optional = tmp_path / "optional"
    write(optional / "cat" / "fresh" / "SKILL.md", "---\nname: fresh\ndescription: d\n---\nbody\n")
    write(optional / "cat" / "fresh" / "scripts" / "run.py", "print(1)\n")
    write(optional / "cat" / "fresh" / ".hidden", "never shipped\n")
    write(optional / "cat" / "moved" / "SKILL.md", "---\nname: moved\ndescription: d\n---\nnew body\n")
    write(optional / "cat" / "stub" / "SKILL.md", STUB)
    home = tmp_path / "h"
    write(home / "config.yaml", "_config_version: 57\n")
    skills = home / "skills"
    for rel in ("cat/fresh", "cat/moved", "cat/stub", "gone-from-catalog", "remote"):
        write(skills / rel / "SKILL.md", "installed copy\n")
    fresh = bundle_hash(optional / "cat" / "fresh")

    def entry(source: str, identifier: str, path: str, content_hash: str = "sha256:0000000000000000") -> dict:
        return {"source": source, "identifier": identifier, "trust_level": "builtin", "scan_verdict": "safe",
                "content_hash": content_hash, "install_path": path, "files": ["SKILL.md"]}

    lock = {"version": 1, "installed": {
        "fresh": entry("official", "official/cat/fresh", "cat/fresh", fresh),
        "moved": entry("official", "official/old-cat/moved", "cat/moved"),
        "stub": entry("official", "official/cat/stub", "cat/stub"),
        "gone-from-catalog": entry("official", "official/cat/gone-from-catalog", "gone-from-catalog"),
        "remote": entry("skills.sh", "skills-sh/someone/remote", "remote"),
        "orphan": entry("official", "official/cat/fresh", "cat/orphan"),
        "escape": entry("official", "official/cat/fresh", "../outside/escape"),
    }}
    write(skills / ".hub" / "lock.json", json.dumps(lock, indent=2))
    return home


def test_skills_check_compares_official_skills_offline_and_writes_nothing(tmp_path: Path) -> None:
    home = world(tmp_path)
    before = files(home)
    done = check(tmp_path)
    assert done.returncode == 0, done.stderr
    title = " " * 19 + "Skill Updates" + " " * 20  # centred over the table, as rich pads it
    assert done.stdout == title + """
┏━━━━━━━━━━━━━━━━━━━┳━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━┓
┃ Name              ┃ Source    ┃ Status           ┃
┡━━━━━━━━━━━━━━━━━━━╇━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━┩
│ fresh             │ official  │ up_to_date       │
│ moved             │ official  │ update_available │
│ stub              │ official  │ unavailable      │
│ gone-from-catalog │ official  │ unavailable      │
│ remote            │ skills.sh │ unavailable      │
│ orphan            │ official  │ orphaned         │
│ escape            │ official  │ invalid_install  │
└───────────────────┴───────────┴──────────────────┘
1 update(s) available across 7 checked skill(s)

""" + ("Orphaned: orphan — lock-file entries whose local directory is missing or replaced by a \n"
       "non-directory. For missing directories, remove the stale entry with: hermes skills uninstall <name>\n\n")
    assert files(home) == before


def test_skills_check_one_name(tmp_path: Path) -> None:
    world(tmp_path)
    done = check(tmp_path, "moved")
    assert done.returncode == 0, done.stderr
    assert "│ moved │ official │ update_available │" in done.stdout
    assert "1 update(s) available across 1 checked skill(s)" in done.stdout


def test_skills_check_with_no_hub_skills_creates_no_hub_state(tmp_path: Path) -> None:
    write(tmp_path / "h" / "config.yaml", "_config_version: 57\n")
    done = check(tmp_path)
    assert (done.returncode, done.stdout) == (0, "No hub-installed skills to check.\n\n")
    assert not (tmp_path / "h" / "skills" / ".hub").exists()
