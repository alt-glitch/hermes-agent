"""Build the terminal beside a staged Python environment, before it becomes selectable."""

import hashlib
import os
import shutil
import subprocess
import tempfile
from collections.abc import Iterator, Mapping
from pathlib import Path

from pm.artifacts.target import Target
from pm.errors import InstallError

_RECIPE = Path("apps/tui/scripts/package.mjs")
_PROJECTS = ("apps/tui", "packages/wire", "packages/terminal-model")


def included(checkout: Path, target: Target) -> bool:
    # OpenTUI does not publish a native Android/bionic binding.
    return target.libc != "bionic" and os.path.lexists(checkout / _RECIPE)


def _file(root: Path, relative: Path) -> bool:
    path = root / relative
    return path.is_file() and path.resolve() == root.resolve() / relative


def _inputs(checkout: Path) -> Iterator[Path]:
    yield _RECIPE
    yield Path("src/pm/lock.json")
    yield from map(Path, ("package.json", "pnpm-lock.yaml", "pnpm-workspace.yaml"))
    for project in _PROJECTS:
        yield Path(project, "package.json")
        for item in sorted((checkout / project / "src").rglob("*")):
            if not item.is_dir() or item.is_symlink() or item.is_junction():
                yield item.relative_to(checkout)


def inputs(checkout: Path, target: Target, base: str) -> str:
    if not included(checkout, target):
        return base
    digest = hashlib.sha256((base + target.value).encode())
    try:
        for relative in _inputs(checkout):
            if not _file(checkout, relative):
                raise InstallError("terminal", f"missing or unsafe build input: {relative}")
            digest.update(relative.as_posix().encode() + b"\0")
            digest.update(hashlib.sha256((checkout / relative).read_bytes()).digest())
    except OSError as error:
        raise InstallError("terminal", str(error)) from error
    return digest.hexdigest()


def ready(root: Path, target: Target) -> bool:
    directory = Path("tui/dist")
    native = directory / "node_modules/@opentui" / f"core-{target.value}"
    library = {"linux": "libopentui.so", "darwin": "libopentui.dylib", "win32": "opentui.dll"}[target.os]
    files = ("hermes-terminal.js", "hermes-tui.js", "node_modules/@opentui/core/index.node.js")
    return all(_file(root, directory / name) for name in files) and _file(root, native / library)


def build(checkout: Path, target: Target, root: Path, env: Mapping[str, str], tools: Mapping[str, Path]) -> None:
    if not included(checkout, target):
        return
    if not {"node", "pnpm"} <= tools.keys():
        raise InstallError("terminal", "missing the managed Node or pnpm package")
    node, pnpm = tools["node"], tools["pnpm"]
    path = os.pathsep.join((str(node.parent), str(pnpm.parent), env.get("PATH", os.defpath)))
    child = {**env, "PATH": path, "CI": "true", "COREPACK_ENABLE_NETWORK": "0"}
    install = [str(pnpm), "--filter", "@hermes/tui...", "install", "--frozen-lockfile", "--ignore-scripts"]
    if env.get("UV_OFFLINE") in ("1", "true"):
        install.append("--offline")
    output = root / "tui/dist"
    try:
        output.parent.mkdir()
        # Keep every workspace write (including node_modules and lock checks) private to this build.
        with tempfile.TemporaryDirectory(dir=root) as directory:
            scratch = Path(directory)
            for relative in _inputs(checkout):
                source, dest = checkout / relative, scratch / relative
                if not _file(checkout, relative):
                    raise InstallError("terminal", f"missing or unsafe build input: {relative}")
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, dest)
            for command, cwd in (
                (install, scratch),
                ([str(node), str(_RECIPE), str(output)], scratch),
                ([str(node), "--experimental-ffi", "--no-warnings", "-e", 'await import("@opentui/core")'], output),
            ):
                if cwd == output and any(p.is_symlink() or p.is_junction() for p in output.rglob("*")):
                    raise InstallError("terminal", "linked runtime dependencies are not relocatable")
                result = subprocess.run(command, cwd=cwd, env=child, capture_output=True, text=True,
                                        encoding="utf-8", errors="replace", timeout=1800)
                if result.returncode:
                    tail = (result.stdout + result.stderr).strip().splitlines()[-12:]
                    raise InstallError("terminal", f"{Path(command[0]).name} failed: " + "\n".join(tail))
        if not ready(root, target):
            raise InstallError("terminal", "incomplete terminal UI or missing native library")
    except (OSError, subprocess.TimeoutExpired) as error:
        raise InstallError("terminal", str(error)) from error
