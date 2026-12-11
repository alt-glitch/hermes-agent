#!/usr/bin/env python3
"""Build a `projects.db` at each stored shape `main` ever created, written by that commit's own code.

    scripts/store/main_projects_fixtures.py OUT_DIR [LABEL ...]

The shapes are the first-parent commits of `main` whose freshly created `projects.db` differs from the
one before it (`sqlite_master` text plus `PRAGMA table_info` of every table), found by creating a db at
every commit of `git log --first-parent -- hermes_cli/projects_db.py`: the shape has not changed since
the store landed, so there is one label plus `head`. For each, the commit's Python files are extracted
with `git archive` from the frozen `main` checkout (`HERMES_MAIN`, default `_refs/hermes-baseline`) into
a scratch tree, and `main`'s interpreter (`MAIN_PYTHON`) runs that tree's own `hermes_cli.projects_db`
to create `OUT_DIR/<label>/projects.db` and fill it through its API (arguments chosen with
`inspect.signature`): projects with several folders, an archived one, an extra labelled folder, the
active-project meta row, discovered repos (with the discovery-policy meta row where the API records
one). `OUT_DIR/<label>/fixture.json` records the label, commit and counts. Nothing is written outside
OUT_DIR; HERMES_HOME is a scratch directory.

Labels: `p01`, `head`. Default: all.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REFS = Path("/home/dev/workspaces/_refs")
MAIN = Path(os.environ.get("HERMES_MAIN", REFS / "hermes-baseline"))
MAIN_PYTHON = os.environ.get("MAIN_PYTHON", str(
    REFS / "baseline-home/installs/d556304942465951/environments/7157f3a74a714911bda81c415b8b479c/venv/bin/python"))

# label -> commit
VERSIONS: dict[str, str] = {
    "p01": "ffa3d3c811",  # 2026-06-25 the store lands: projects, project_folders, project_meta, discovered_repos
    "head": "770108ef16",  # 2026-12-10 same shape as p01
}

# Run by `main`'s interpreter inside the extracted tree: argv = tree, db path.
INNER = r'''
import inspect, io, json, sqlite3, sys, types
from pathlib import Path

tree, db_path = sys.argv[1], Path(sys.argv[2])
sys.path.insert(0, tree)


def _no_installed_main():
    """The interpreter's venv has `main` HEAD installed editable; its finder would serve any module the
    commit lacks from HEAD. Drop it so every import comes from the extracted tree or third-party packages."""
    roots = set()
    for finder in list(sys.meta_path):
        mod = getattr(finder, "__module__", "") or ""
        if mod.startswith("__editable__"):
            roots |= {str(Path(p).parent) for p in getattr(sys.modules.get(mod), "MAPPING", {}).values()}
            sys.meta_path.remove(finder)
    sys.path_hooks[:] = [h for h in sys.path_hooks if "__editable__" not in repr(h)]
    sys.path[:] = [p for p in sys.path if "__editable__" not in p]
    sys.path_importer_cache.clear()
    return roots


EDITABLE_ROOTS = _no_installed_main()


def _yaml_stand_in():
    """Later commits import hermes_cli.config, which imports PyYAML; main's environment has ruamel only."""
    try:
        import yaml  # noqa: F401
        return
    except ImportError:
        pass
    from ruamel.yaml import YAML
    from ruamel.yaml.error import YAMLError
    mod = types.ModuleType("yaml")
    def safe_load(stream):
        return YAML(typ="safe", pure=True).load(stream)
    def safe_dump(data, stream=None, **kw):
        y = YAML(typ="safe", pure=True)
        y.default_flow_style = kw.get("default_flow_style", False)
        if stream is None:
            buf = io.StringIO(); y.dump(data, buf); return buf.getvalue()
        y.dump(data, stream)
    for name in ("SafeLoader", "Loader", "FullLoader", "SafeDumper", "Dumper"):
        setattr(mod, name, type(name, (), {}))
    mod.safe_load, mod.load, mod.full_load = safe_load, (lambda s, Loader=None: safe_load(s)), safe_load
    mod.safe_dump, mod.dump, mod.YAMLError = safe_dump, (lambda d, s=None, Dumper=None, **kw: safe_dump(d, s, **kw)), YAMLError
    sys.modules["yaml"] = mod


_yaml_stand_in()

import hermes_cli.projects_db as pdb


def call(name, /, *args, **kwargs):
    """Call `name` with the keyword arguments its signature at this commit accepts."""
    fn = getattr(pdb, name)
    params = inspect.signature(fn).parameters
    return fn(*args, **{k: v for k, v in kwargs.items() if k in params})


conn = pdb.connect(db_path)
agent = call("create_project", conn, name="Hermes Agent", slug="hermes-agent",
             folders=["/home/ada/src/hermes-agent", "/home/ada/src/hermes-docs"],
             description="The agent — and its docs.", icon="🛰", color="#7c3aed", board_slug="hermes")
cafe = call("create_project", conn, name="Café Résumé 日本", folders=["/home/ada/src/café-résumé"],
            primary_path="/home/ada/src/café-résumé", description="Non-ASCII everywhere: été, 東京.")
old = call("create_project", conn, name="Old Experiments", folders=["/home/ada/old/experiments"])
call("add_folder", conn, agent, "/home/ada/src/hermes-website", label="site — web")
call("archive_project", conn, old)
call("set_active", conn, agent)
call("record_discovered_repos", conn, [("/home/ada/src/hermes-agent", "hermes-agent"),
                                       ("/home/ada/src/zürich-map", None), ("/home/ada/src/café-résumé", "café")],
     policy_key="roots:/home/ada/src")
conn.commit()
conn.close()

loaded_from_main = [m.__file__ for m in list(sys.modules.values())
                    if getattr(m, "__file__", None) and any(m.__file__.startswith(r) for r in EDITABLE_ROOTS)]
if loaded_from_main:
    raise SystemExit(f"modules served by the installed main HEAD: {loaded_from_main}")

conn = sqlite3.connect(db_path)
conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
count = lambda t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
result = {"projects": count("projects"), "archived": conn.execute("SELECT COUNT(*) FROM projects WHERE archived").fetchone()[0],
          "folders": count("project_folders"), "meta": dict(conn.execute("SELECT key, value FROM project_meta")),
          "discovered_repos": count("discovered_repos")}
conn.close()
print(json.dumps(result, ensure_ascii=False))
'''


def build(label: str, out: Path) -> dict:
    commit = VERSIONS[label]
    target = out / label
    shutil.rmtree(target, ignore_errors=True)
    target.mkdir(parents=True)
    with tempfile.TemporaryDirectory(prefix=f"mainprojects-{label}-") as scratch:
        tree, home = Path(scratch) / "tree", Path(scratch) / "home"
        tree.mkdir()
        home.mkdir()
        archive = subprocess.run(["git", "-C", str(MAIN), "archive", commit, "--", "*.py"],
                                 check=True, capture_output=True).stdout
        subprocess.run(["tar", "-x", "-C", str(tree)], input=archive, check=True)
        inner = Path(scratch) / "fill.py"
        inner.write_text(INNER)
        env = {"HERMES_HOME": str(home), "HOME": str(home), "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}
        done = subprocess.run([MAIN_PYTHON, "-I", str(inner), str(tree), str(target / "projects.db")],
                              cwd=home, env=env, capture_output=True, text=True, timeout=300)
    if done.returncode != 0:
        raise RuntimeError(f"{label} ({commit}): {done.stderr[-2000:]}")
    for leftover in target.iterdir():
        if leftover.name not in ("projects.db", "fixture.json"):
            leftover.unlink()  # empty -wal / -shm after the checkpoint
    result = json.loads(done.stdout.strip().splitlines()[-1])
    (target / "fixture.json").write_text(json.dumps({"label": label, "commit": commit, **result}, ensure_ascii=False))
    return result


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    out = Path(argv[0]).resolve()
    labels = argv[1:] or list(VERSIONS)
    out.mkdir(parents=True, exist_ok=True)
    failed = 0
    for label in labels:
        try:
            print(label, build(label, out), flush=True)
        except Exception as error:  # report every label, then fail
            failed += 1
            print(label, "FAILED", error, flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
