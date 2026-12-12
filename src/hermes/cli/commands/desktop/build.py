"""The app built by the workspace recipes, with a source receipt and staged package publication."""

import hashlib
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from hermes.core.fs import FileLock, atomic_write

_IGNORE = frozenset({"node_modules", "build", "dist", "release", ".git", ".cache", ".vite", "coverage"})
_ASSETS = re.compile(r"""<(?:script|link)\s[^>]*?(?:src|href)=["']([^"']+)["']""", re.IGNORECASE)


def _architecture() -> str:
    machine = platform.machine().lower()
    return {"x86_64": "x64", "amd64": "x64", "aarch64": "arm64", "x86": "ia32"}.get(machine, machine)


def packaged(release: Path) -> Path | None:
    """electron-builder leaves unpacked directories for several platforms side by side."""
    arch = _architecture()
    if sys.platform == "darwin":
        folders = ("mac-arm64", "mac") if arch == "arm64" else ("mac",)
        names = ("Hermes.app/Contents/MacOS/Hermes",)
    else:
        prefix = "win" if sys.platform == "win32" else "linux"
        arch_suffix = "" if arch == "x64" else "-" + arch
        folders = (f"{prefix}{arch_suffix}-unpacked",)
        names = ("Hermes.exe",) if sys.platform == "win32" else ("Hermes", "hermes")
    return next((p for folder in folders for name in names if (p := release / folder / name).is_file()), None)


def electron(app: Path) -> Path | None:
    """Use the linked Electron package directly. Its package-manager launcher can trigger a download."""
    package = app / "node_modules/electron"
    if (package / "package.json").is_file():
        try:
            name = (package / "path.txt").read_text(encoding="utf-8-sig").strip()
        except (OSError, UnicodeError):
            return None
        if name and not Path(name).is_absolute() and ".." not in Path(name).parts:
            path = package / "dist" / name
            if path.is_file():
                return path
    return None


def _missing(dist: Path) -> Path | None:
    """A source stamp cannot detect a half-replaced build or a missing native terminal binding."""
    entry = dist / "renderer/index.html"
    native = dist / "native/node-pty/prebuilds" / f"{sys.platform}-{_architecture()}" / "pty.node"
    required = (entry, dist / "main.js", dist / "preload.cjs", dist / "guest.cjs", dist / "pty-host.cjs", native)
    for path in required:
        if not path.is_file():
            return path
    for ref in _ASSETS.findall(entry.read_text(encoding="utf-8-sig", errors="replace")):
        if ref.startswith(("//", "#")) or ":" in ref:
            continue
        path = entry.parent / ref.split("?", 1)[0].split("#", 1)[0].lstrip("/")
        if not path.is_file():
            return path
    return None


def _bundle(exe: Path) -> Path:
    resources = exe.parents[1] / "Resources" if sys.platform == "darwin" else exe.parent / "resources"
    return resources / "app.asar.unpacked/dist"


def _publish(stage: Path, release: Path) -> Path:
    """Swap only this platform's app. Installers and builds for other platforms stay in place."""
    exe = packaged(stage)
    if exe is None:
        raise RuntimeError("the packager produced no launchable app for this platform")
    if missing := _missing(_bundle(exe)):
        raise RuntimeError(f"incomplete staged package, missing {missing}")
    relative = exe.relative_to(stage)
    folder = relative.parts[0]
    release.mkdir(exist_ok=True)
    old = release / folder
    backup = release / ".previous" / folder
    backup.parent.mkdir(exist_ok=True)
    if old.exists():
        if backup.exists():
            shutil.rmtree(backup)
        old.rename(backup)
    try:
        (stage / folder).rename(old)
    except OSError:
        if backup.exists() and not old.exists():
            backup.rename(old)
        raise
    return release / relative


@dataclass(frozen=True, slots=True)
class Workspace:
    root: Path

    @property
    def app(self) -> Path:
        return self.root / "apps/desktop"

    @property
    def release(self) -> Path:
        return self.app / "release"

    def lock(self, home: Path) -> FileLock:
        checkout = hashlib.sha256(os.fsencode(os.path.normcase(self.root.resolve()))).hexdigest()[:24]
        locks = home / "locks"
        locks.mkdir(parents=True, exist_ok=True)
        return FileLock(locks / f"desktop-build-{checkout}.lock", timeout=0)

    def _digest(self) -> str:
        """Hash source contents, including uncommitted edits and workspace dependencies."""
        digest = hashlib.sha256(f"{sys.platform}/{_architecture()}".encode())
        trees = [self.app / name for name in ("assets", "ipc", "locales", "main", "packaging", "preload", "scripts",
                                               "src")]
        trees.extend((self.root / "packages/wire", self.root / "packaging"))
        files = [self.root / name for name in ("package.json", "pnpm-lock.yaml", "pnpm-workspace.yaml")]
        files.extend((self.app / "package.json", self.app / "tsconfig.json"))
        for tree in trees:
            for folder, dirs, names in tree.walk():
                dirs[:] = sorted(d for d in dirs if d not in _IGNORE)
                files.extend(folder / name for name in sorted(names))
        for path in files:
            if path.is_file():
                digest.update(os.fsencode(path.relative_to(self.root)) + b"\0")
                with path.open("rb") as stream:
                    digest.update(hashlib.file_digest(stream, "sha256").digest())
        return digest.hexdigest()

    def _recover(self) -> None:
        if packaged(self.release):
            return
        previous = self.release / ".previous"
        if exe := packaged(previous):
            folder = exe.relative_to(previous).parts[0]
            (previous / folder).rename(self.release / folder)

    def prepare(self, *, source: bool, force: bool, env: Mapping[str, str]) -> Path:
        """Under the checkout lock, return the verified executable or keep the prior package."""
        self._recover()
        stamp = self.app / "build" / ("desktop-source.sha256" if source else "desktop-packaged.sha256")
        digest = self._digest()
        exe = electron(self.app) if source else packaged(self.release)
        if (not force and exe and stamp.is_file() and stamp.read_bytes() == digest.encode()
                and not _missing(self.app / "dist" if source else _bundle(exe))):
            label = "source build" if source else "packaged app"
            print(f"✓ Desktop {label} is up to date (content stamp matches)")
            return exe
        stamp.parent.mkdir(exist_ok=True)
        stamp.unlink(missing_ok=True)
        self._dependencies(env)
        vite = self.app / "src/node_modules/.bin" / ("vite.cmd" if os.name == "nt" else "vite")
        subprocess.run([str(vite), "build", "--config", "src/vite.config.ts"], env=env, cwd=self.app, check=True)
        if source:
            subprocess.run(["bun", "--no-install", "scripts/build.ts"], env=env, cwd=self.app, check=True)
            if missing := _missing(self.app / "dist"):
                raise RuntimeError(f"incomplete source build, missing {missing}")
            exe = electron(self.app)
            if not exe:
                raise RuntimeError("the prepared Electron runtime is missing")
        else:
            with tempfile.TemporaryDirectory(prefix="desktop-", dir=stamp.parent) as folder:
                subprocess.run(["bun", "--no-install", "scripts/package.ts", "--dir",
                                f"--config.directories.output={folder}"], env=env, cwd=self.app, check=True)
                exe = _publish(Path(folder), self.release)
        atomic_write(stamp, digest)
        return exe

    def _dependencies(self, env: Mapping[str, str]) -> None:
        for tool in ("pnpm", "node", "bun"):
            if not shutil.which(tool, path=env.get("PATH")):
                raise RuntimeError(f"{tool} is required to build Hermes Desktop. "
                                   "Install the workspace tools or use --skip-build with a prepared app.")
        subprocess.run(["pnpm", "install", "--frozen-lockfile"], env=env, cwd=self.root, check=True)
        if not electron(self.app):
            subprocess.run(["node", "install.js"], env=env, cwd=self.app / "node_modules/electron", check=True)
