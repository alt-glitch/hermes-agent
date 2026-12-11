"""Bundled-skills sync run by several processes on one home at once (the CLI, the RPC server and
the gateway all sync at start).

Each process seeds a fresh home, then all of them apply a bundle update at the same moment. After
both rounds every skill must equal the bundle, the manifest must record each skill's shipped hash,
no `.bak` swap directory may be left, and no process may have logged a failed copy or update.
Without the sync lock, two copies race into one directory and an update's swap is undone half way
by another process's crash recovery (evidence: `_refs/tmp/tools3/skills-sync/`).
"""

import shutil
import subprocess
import sys
from pathlib import Path

from hermes.tools.knowledge.skills.sync import MANIFEST, read_manifest_file, tree_hash

WORKERS = 4
SKILLS = 40

CHILD = r"""
import logging, sys, time
from pathlib import Path
from hermes.core.home import Home
from hermes.tools.knowledge.skills.sync import ensure_bundled as sync_bundled_skills
logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
home, bundle, start = Path(sys.argv[1]), Path(sys.argv[2]), float(sys.argv[3])
while time.time() < start:
    pass
sync_bundled_skills(Home.at(home), bundled_dir=bundle, environ={})
"""


def _bundle(root: Path, version: int) -> Path:
    bundle = root / f"bundle{version}"
    for i in range(SKILLS):
        skill = bundle / f"cat{i % 4}" / f"skill{i}"
        (skill / "scripts").mkdir(parents=True)
        (skill / "SKILL.md").write_text(f"---\nname: skill{i}\ndescription: d{i}\n---\nv{version}\n" + "x" * 4000)
        for j in range(5):
            (skill / "scripts" / f"s{j}.py").write_text(f"# v{version} {j}\n" + "y" * 20000)
    return bundle


def _round(home: Path, bundle: Path) -> list[str]:
    import time

    start = f"{time.time() + 1.0:.3f}"
    children = [subprocess.Popen([sys.executable, "-c", CHILD, str(home), str(bundle), start],
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True) for _ in range(WORKERS)]
    outputs = [child.communicate(timeout=120)[0] for child in children]
    assert [c.returncode for c in children] == [0] * WORKERS, outputs
    return outputs


def _check(home: Path, bundle: Path, outputs: list[str]) -> None:
    skills = home / "skills"
    manifest = read_manifest_file(skills / MANIFEST)
    for i in range(SKILLS):
        shipped = bundle / f"cat{i % 4}" / f"skill{i}"
        copy = skills / f"cat{i % 4}" / f"skill{i}"
        assert tree_hash(copy) == tree_hash(shipped), f"skill{i} differs from the bundle"
        assert manifest.get(f"skill{i}") == tree_hash(shipped), f"skill{i} recorded as {manifest.get(f'skill{i}')!r}"
    assert not list(skills.rglob("*.bak")), "a swap directory was left behind"
    failures = [line for out in outputs for line in out.splitlines() if "Failed" in line or "Traceback" in line]
    assert not failures, failures


def test_concurrent_syncs_leave_one_consistent_copy(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    first, second = _bundle(tmp_path, 1), _bundle(tmp_path, 2)
    _check(home, first, _round(home, first))
    _check(home, second, _round(home, second))
    shutil.rmtree(first)
