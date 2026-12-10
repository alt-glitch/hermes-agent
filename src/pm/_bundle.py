"""`hermes pm bundle --out DIR`: a relocatable payload the platform bundlers wrap.

    DIR/manifest.json  {"schema": 1, "repo", "venv", "store", "target",
                        "runtime": {"commands": {"hermes": ...}}}  (paths relative to DIR)
    DIR/repo/          the checkout at --ref (`git archive`)
    DIR/store/         the tool entries the target needs, and their store.json
    DIR/venv/          a relocatable venv with Hermes installed into it (not editable)
    DIR/bin/hermes     the launcher (`hermes.cmd` on Windows), finding everything relative to itself

The payload is staged beside DIR and renamed into place whole: a killed bundle leaves the previous
payload or none, never a mix.
"""

from __future__ import annotations

import argparse
import io
import os
import shutil
import subprocess
import tarfile
from pathlib import Path

from pm._errors import InstallError
from pm._fs import publish_tree, remove_tree, write_json
from pm._install import Session, tool_env_of
from pm._layout import Layout
from pm._packages import Role, closure, get
from pm._store import StoreState
from pm._venv import child_env, site_packages


def bundle(args: argparse.Namespace) -> int:
    layout = Layout.resolve()
    out = Path(args.out).resolve()
    staging = out.with_name(f".{out.name}.staging")
    remove_tree(staging)
    staging.mkdir(parents=True)
    session = Session(layout)
    try:
        _repo(layout.checkout, args.ref or "HEAD", staging / "repo")
        entries = _store(session, staging / "store")
        python = next(e for e in entries if e.package == "python")
        uv = next(e for e in entries if e.package == "uv")
        _venv(session, staging, python.name, uv.name, args.cache or layout.uv_cache)
        _launcher(staging, layout, python.name)
        write_json(staging / "manifest.json", {
            "schema": 1, "repo": "repo", "venv": "venv", "store": "store", "target": layout.target.value,
            "runtime": {"commands": {"hermes": "bin/hermes.cmd" if layout.target.windows else "bin/hermes"}}})
    except (InstallError, OSError, subprocess.CalledProcessError) as error:
        remove_tree(staging)
        print(f"✗ bundle: {error}")
        return 1
    remove_tree(out)
    publish_tree(staging, out)
    print(f"✓ payload for {layout.target.value} in {out}")
    return 0


def _repo(checkout: Path, ref: str, dest: Path) -> None:
    archive = subprocess.run(["git", "-C", str(checkout), "archive", "--format=tar", ref], capture_output=True,
                             check=True, timeout=600).stdout
    dest.mkdir()
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        tar.extractall(dest, filter="data")


def _store(session: Session, dest: Path) -> list:
    names = [n for n in session.lock.names if session.supported(n)
             and get(n).role in (Role.REQUIRED, Role.DEFAULT)]
    entries = []
    with session.lock_store() as lease:
        for name in closure([*names, "uv"]):
            entry = session.store.ensure(lease, get(name), session.lock[name], session.target, "",
                                         mirror_file=session.layout.mirror_file)
            shutil.copytree(session.store.path(entry.name), dest / entry.name, symlinks=True,
                            copy_function=_link_or_copy)
            entries.append(entry)
    write_json(dest / "store.json", {**_bare(StoreState({e.name: e for e in entries}))})
    return entries


def _bare(state: StoreState) -> dict:
    import json

    return json.loads(state.to_bytes())


def _link_or_copy(source: str, target: str) -> None:
    try:
        os.link(source, target)
    except OSError:
        shutil.copy2(source, target)


def _venv(session: Session, staging: Path, python_entry: str, uv_entry: str, cache: Path) -> None:
    python = session.tool("python", session.store.read().entries[python_entry])
    uv = session.tool("uv", session.store.read().entries[uv_entry])
    venv, repo = staging / "venv", staging / "repo"
    env = child_env(session.layout.environ, uv_cache=cache, extra=tool_env_of([python, uv]))
    subprocess.run([str(uv.executable), "venv", "--relocatable", "--python", str(python.executable), str(venv)],
                   env=env, check=True, capture_output=True, timeout=600)
    project = session.project()
    extras = [arg for extra in sorted(project.default_selection(frozenset(), frozenset()) - project.opt_in)
              for arg in ("--extra", extra)]
    subprocess.run([str(uv.executable), "sync", "--frozen", "--no-editable", "--project", str(repo),
                    "--python", str(python.executable), *extras],
                   env={**env, "UV_PROJECT_ENVIRONMENT": str(venv)}, cwd=repo, check=True, capture_output=True,
                   timeout=3600)
    if site_packages(venv) is None:
        raise InstallError("bundle", "the payload venv has no site-packages")


def _launcher(staging: Path, layout: Layout, python_entry: str) -> None:
    folder = staging / "bin"
    folder.mkdir()
    snippet = ("import sys, pathlib; root = pathlib.Path(sys.argv.pop(1)); "
               "import site; [site.addsitedir(str(p)) for p in sorted((root / 'venv').glob('lib*/**/site-packages'))]; "
               "from hermes.cli.entry import main; sys.exit(main())")
    if layout.target.windows:
        (folder / "hermes.cmd").write_text(
            f'@echo off\r\n"%~dp0..\\store\\{python_entry}\\python.exe" -I -c "{snippet}" "%~dp0.." %*\r\n',
            encoding="utf-8")
        return
    script = folder / "hermes"
    script.write_text('#!/bin/sh\nroot="$(cd "$(dirname "$0")/.." && pwd)"\n'
                      f'exec "$root/store/{python_entry}/bin/python3" -I -c "{snippet}" "$root" "$@"\n',
                      encoding="utf-8")
    script.chmod(0o755)
