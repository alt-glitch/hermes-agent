"""`hermes pm bundle --out DIR`: a relocatable payload the platform bundlers wrap.

    DIR/manifest.json  {"schema": 1, "repo", "venv", "store", "target",
                        "runtime": {"commands": {"hermes": ...}}}  (paths relative to DIR)
    DIR/repo/          the checkout at --ref (`git archive`)
    DIR/store/         the tool entries the target needs, and their store.json
    DIR/venv/          a relocatable venv with Hermes installed into it (not editable)
    DIR/bin/hermes     the launcher (`hermes.exe` on Windows), finding everything relative to itself

Publication keeps the previous payload in a named sibling for recovery. New builds never
reuse temporary directories or remove unrelated output directories.
"""

import argparse
import io
import os
import re
import shutil
import subprocess
import tarfile
from pathlib import Path

from pm.artifacts.packages import Role, get
from pm.disk.fs import remove_tree, write_json
from pm.disk.payload import staging_directory
from pm.disk.store import StoreState
from pm.environments import terminal
from pm.environments.install import Session, tool_env_of
from pm.environments.venv import child_env, site_packages
from pm.errors import InstallError
from pm.layout import Layout, validate_payload


def bundle(args: argparse.Namespace) -> int:
    layout = Layout.resolve()
    out = Path(args.out).absolute()
    session = Session(layout)
    try:
        with staging_directory(out, lambda path: validate_payload(path, layout.target)) as staging:
            commit = _commit(layout.checkout, args.ref or "HEAD")
            stamp = _stamp(layout.checkout, commit)
            _repo(layout.checkout, commit, staging / "repo")
            entries = _store(session, staging / "store")
            python = next(e for e in entries if e.package == "python")
            uv = next(e for e in entries if e.package == "uv")
            _venv(session, staging, python.name, uv.name, args.cache or layout.uv_cache)
            if terminal.included(staging / "repo", layout.target):
                tools = {entry.package: session.tool(entry.package, entry).executable
                         for entry in entries if entry.package in ("node", "pnpm")}
                terminal.build(staging / "repo", layout.target, staging, layout.environ, tools)
            launcher = _launcher(staging, layout, python.name, _tool_env(session, entries, staging))
            write_json(staging / "manifest.json", {
                "schema": 1, "repo": "repo", "venv": "venv", "store": "store", "target": layout.target.value,
                "commit": commit,
                "runtime": {"commands": {"hermes": launcher}}})
            write_json(staging / "install-stamp.json", stamp)
    except (InstallError, OSError, subprocess.CalledProcessError) as error:
        print(f"✗ bundle: {error}")
        return 1
    print(f"✓ payload for {layout.target.value} in {out}")
    return 0


def _commit(checkout: Path, ref: str) -> str:
    return subprocess.run(["git", "-C", str(checkout), "rev-parse", "--verify", "--end-of-options",
                           f"{ref}^{{commit}}"], capture_output=True, text=True,
                          check=True, timeout=60).stdout.strip()


def _stamp(checkout: Path, commit: str) -> dict[str, object]:
    """A sealed CLI runtime is updated by replacing the package. No release tag means a commit build."""
    tags = subprocess.run(["git", "-C", str(checkout), "tag", "--points-at", commit, "--sort=-version:refname"],
                          capture_output=True, text=True, check=True, timeout=60).stdout.splitlines()
    version = r"v(?:0|[1-9]\d{0,2})\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)"
    tag = next((t for t in tags if re.fullmatch(version, t)), None)
    if not tag:
        tag = next((t for t in tags if re.fullmatch(r"canary\.20\d{6}T\d{6}Z-" + version, t)), None)
    return {"schemaVersion": 2, "commit": commit, "source": "git" if tag else "commit-build",
            "displayVersion": tag.rsplit("v", 1)[1] if tag else f"git.{commit[:7]}", "tag": tag,
            "distribution": "runtime", "payload": "runtime", "updateMechanism": "external"}


def _tool_env(session: Session, entries: list, staging: Path) -> dict[str, list[str] | str]:
    """The env the payload's tools contribute, as paths relative to the payload root."""
    from pm.environments.install import make_tool

    path_dirs: list[str] = []
    other: dict[str, list[str] | str] = {}
    for entry in entries:
        package = get(entry.package)
        if package.role is Role.INTERNAL:
            continue
        tool = make_tool(package, entry, staging / "store" / entry.name, session.target)
        for key, value in tool.env.items():
            if isinstance(value, tuple):
                path_dirs.extend(os.path.relpath(v, staging) for v in value)
            else:
                other[key] = os.path.relpath(value, staging)
    return {"PATH": path_dirs, **other}


def _repo(checkout: Path, ref: str, dest: Path) -> None:
    archive = subprocess.run(["git", "-C", str(checkout), "archive", "--format=tar", ref], capture_output=True,
                             check=True, timeout=600).stdout
    dest.mkdir()
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        tar.extractall(dest, filter="data")


def _store(session: Session, dest: Path) -> list:
    entries = []
    with session.lock_store() as lease:
        for name in session.bundle_tools():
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
    if os.name != "nt":
        # bin/python links to the build machine's store; the launcher runs the payload's own
        # Python on the venv's site-packages instead, so nothing in the payload points outside it
        remove_tree(venv / "bin")


# The pinned Windows interpreter already carries pip. Its distlib chooses the
# native x64 or ARM64 console stub, including support for <launcher_dir>.
_MINT = r"""
import sys
from pip._vendor.distlib.scripts import ScriptMaker

maker = ScriptMaker(None, sys.argv[1])
maker.variants = {""}
maker.executable = sys.argv[2]
maker.script_template = sys.stdin.buffer.read().decode("utf-8").replace("%", "%%")
maker.make("hermes = hermes.cli.entry:main", {"interpreter_args": ["-I", "-B"]})
"""


def _mint(interpreter: Path, folder: Path, relative: str, wrapper: str) -> None:
    subprocess.run([str(interpreter), "-I", "-B", "-c", _MINT, str(folder), relative],
                   input=wrapper.encode("utf-8"), check=True, timeout=60)
    if not (folder / "hermes.exe").is_file():
        raise InstallError("bundle", "the native Windows launcher was not created")


def _windows_launcher(staging: Path, python: str, env: dict[str, list[str] | str]) -> str:
    wrapper = f"""import os, site, sys
from pathlib import Path

root = Path(sys.argv[0]).resolve().parents[1]
for key, value in {env!r}.items():
    if key == "PATH":
        paths = [str(root / item) for item in value]
        if os.environ.get(key):
            paths.append(os.environ[key])
        os.environ[key] = os.pathsep.join(paths)
    else:
        os.environ[key] = str(root / value)
packages = str(root / "venv/Lib/site-packages")
sys.path.insert(0, packages)
site.addsitedir(packages)
from hermes.cli.entry import main
sys.exit(main())
"""
    folder = staging / "bin"
    interpreter = staging / "store" / python / "python.exe"
    relative = rf"<launcher_dir>\..\store\{python}\python.exe"
    _mint(interpreter, folder, relative, wrapper)
    (folder / "hermes.cmd").write_bytes(b'@"%~dp0hermes.exe" %*\r\n')
    return "bin/hermes.exe"


def _launcher(staging: Path, layout: Layout, python_entry: str, env: dict[str, list[str] | str]) -> str:
    folder = staging / "bin"
    folder.mkdir()
    if layout.target.windows:
        return _windows_launcher(staging, python_entry, env)
    snippet = ("import sys, pathlib; root = pathlib.Path(sys.argv.pop(1)); import site; "
               "[site.addsitedir(str(p)) for p in sorted((root / 'venv').glob('lib*/**/site-packages'))]; "
               "from hermes.cli.entry import main; sys.exit(main())")
    paths = env.get("PATH", [])
    exports = {k: v for k, v in env.items() if k != "PATH" and isinstance(v, str)}
    # a link to the launcher (~/.local/bin/hermes, a package's /usr/bin) still finds the payload
    resolve = ('p="$0"\nwhile [ -L "$p" ]; do l=$(readlink "$p"); '
               'case $l in /*) p=$l ;; *) p=$(dirname "$p")/$l ;; esac; done\n'
               'root="$(cd "$(dirname "$p")/.." && pwd)"\n')
    path_line = ":".join(f"$root/{p}" for p in paths)
    lines = [f'export PATH="{path_line}${{PATH:+:$PATH}}"'] if paths else []
    lines += [f'export {k}="$root/{v}"' for k, v in exports.items()]
    script = folder / "hermes"
    script.write_text("#!/bin/sh\n" + resolve + "\n".join(lines) + "\n"
                      f'exec "$root/store/{python_entry}/bin/python3" -I -c "{snippet}" "$root" "$@"\n',
                      encoding="utf-8")
    script.chmod(0o755)
    return "bin/hermes"
