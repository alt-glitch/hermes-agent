"""The tools pm provisions, as data: what each is, how its artifacts unpack, where its binary is,
what it exports, and where `pm update` finds new releases.

A package supports exactly the targets its lock row pins (PM-08: a positive list, no gaps table).
Keys of per-target tables are looked up most specific first: the target (`linux-arm64-bionic`),
its OS (`linux`), `posix` for every non-Windows target, then `*`.
"""

from __future__ import annotations

import enum
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Final

from pm.artifacts.target import Target


class Role(enum.Enum):
    REQUIRED = "required"  # in the bare install's closure
    DEFAULT = "default"  # optional, but a bare install carries it; a failure only warns
    OPTIONAL = "optional"  # installed when named
    INTERNAL = "internal"  # used by pm itself (uv, dmgbuild); never on PATH, never a root


class Unpack(enum.Enum):
    ARCHIVE = "archive"  # tar.* / zip, a single top-level directory dropped
    TREE = "tree"  # tar.* / zip unpacked as is
    DEB = "deb"  # an ar archive's data.tar, members under `prefix` only, prefix dropped
    NPM = "npm"  # an npm tarball: the contents of package/ (or package/<pick>) into `into`
    FILE = "file"  # the downloaded file itself, kept under `into`
    VCRT = "vcrt"  # the target's redistributable MSVC runtime DLLs out of a .vsix, flat
    SFX = "sfx"  # a Windows self-extracting archive, run with -o<dir> (Windows hosts only)
    EXTERNAL = "external"  # not a download pm unpacks (a docker:// image)


TERMUX_PREFIX: Final = "data/data/com.termux/files/usr/"


@dataclass(frozen=True, slots=True)
class Step:
    unpack: Unpack
    into: str = ""
    prefix: str = ""  # DEB: the member prefix kept
    pick: str = ""  # NPM: a subdirectory of package/
    flat: bool = False  # DEB: shared libraries only, flat into `into`


@dataclass(frozen=True, slots=True)
class Source:
    """Where `pm update` and `pm lock --bump` find releases and how artifact URLs are spelled.
    `urls` maps a target key to URL templates (`{version}`, `{tag}`, `{v[0]}`...); a target with
    no template keeps the URLs it is pinned to."""

    kind: str  # "github" | "npm" | "node"
    repo: str  # owner/repo, or the npm package name
    tag: str = "{version}"
    urls: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    prereleases: bool = False


@dataclass(frozen=True, slots=True)
class Package:
    name: str
    role: Role
    binary: Mapping[str, str]
    tree: bool = False  # unpack archives as they are (no single top directory to drop)
    on_path: bool = True
    deps: tuple[str, ...] = ()
    env: Mapping[str, str] = field(default_factory=dict)  # "{entry}" / "{store}" expand
    entry: str = "{name}-{version}-{target}"
    marker: str = ""  # a file the staged entry must carry (Playwright's INSTALLATION_COMPLETE)
    source: Source | None = None

    def binary_path(self, target: Target) -> str | None:
        return lookup(self.binary, target)

    def step(self, url: str, index: int) -> Step:
        """How the artifact at *url* (the *index*-th of its row) unpacks: decided by what the
        artifact is, so a lock row with more or fewer files cannot go out of step with a table."""
        name = url.rsplit("/", 1)[-1].lower()
        if url.startswith("docker://"):
            return Step(Unpack.EXTERNAL)
        if name.endswith(".deb"):
            if "packages.termux.dev" in url:
                return Step(Unpack.DEB, prefix=TERMUX_PREFIX)
            return Step(Unpack.DEB, prefix="usr/lib/", flat=True)
        if name.endswith(".vsix"):
            return Step(Unpack.VCRT)
        if name.endswith(".7z.exe"):
            return Step(Unpack.SFX)
        if name.endswith((".txt", ".asc")):
            return Step(Unpack.FILE, into="_meta")
        if self.name == "npm":
            return Step(Unpack.NPM, into="lib/node_modules/npm")
        if self.name == "pnpm":
            return Step(Unpack.NPM) if index == 0 else Step(Unpack.NPM, into="dist", pick="dist")
        return Step(Unpack.TREE if self.tree else Unpack.ARCHIVE)

    def entry_name(self, version: str, target: Target) -> str:
        return self.entry.format(name=self.name, version=version, target=target.value,
                                 revision=version.partition("+")[0])


def lookup[V](table: Mapping[str, V], target: Target) -> V | None:
    for key in (target.value, target.os, "posix" if not target.windows else "", "*"):
        if key and key in table:
            return table[key]
    return None


_GH: Final = "https://github.com/{repo}/releases/download/{tag}/"

PACKAGES: Final[Mapping[str, Package]] = {p.name: p for p in (
    Package("uv", Role.INTERNAL, {"win32": "uv.exe", "linux-arm64-bionic": "bin/uv", "posix": "uv"},
            on_path=False,
            source=Source("github", "astral-sh/uv", urls={
                "linux-x64": (_GH + "uv-x86_64-unknown-linux-gnu.tar.gz",),
                "linux-arm64": (_GH + "uv-aarch64-unknown-linux-gnu.tar.gz",),
                "linux-x64-musl": (_GH + "uv-x86_64-unknown-linux-musl.tar.gz",),
                "linux-arm64-musl": (_GH + "uv-aarch64-unknown-linux-musl.tar.gz",),
                "darwin-x64": (_GH + "uv-x86_64-apple-darwin.tar.gz",),
                "darwin-arm64": (_GH + "uv-aarch64-apple-darwin.tar.gz",),
                "win32-x64": (_GH + "uv-x86_64-pc-windows-msvc.zip",),
                "win32-arm64": (_GH + "uv-aarch64-pc-windows-msvc.zip",)})),
    Package("python", Role.REQUIRED, {"win32": "python.exe", "posix": "bin/python3"}),
    Package("node", Role.REQUIRED, {"win32": "node.exe", "posix": "bin/node"},
            source=Source("node", "node", tag="v{version}", urls={
                "linux-x64": ("https://nodejs.org/dist/{tag}/node-{tag}-linux-x64.tar.xz",),
                "linux-arm64": ("https://nodejs.org/dist/{tag}/node-{tag}-linux-arm64.tar.xz",),
                "darwin-x64": ("https://nodejs.org/dist/{tag}/node-{tag}-darwin-x64.tar.xz",),
                "darwin-arm64": ("https://nodejs.org/dist/{tag}/node-{tag}-darwin-arm64.tar.xz",),
                "win32-x64": ("https://nodejs.org/dist/{tag}/node-{tag}-win-x64.zip",),
                "win32-arm64": ("https://nodejs.org/dist/{tag}/node-{tag}-win-arm64.zip",)})),
    # npm-cli.js resolves its own lib relative to itself and runs on the node on PATH.
    Package("npm", Role.REQUIRED, {"win32": "npm.cmd", "posix": "bin/npm"}, deps=("node",),
            source=Source("npm", "npm", urls={"*": ("https://registry.npmjs.org/npm/-/npm-{version}.tgz",)})),
    Package("pnpm", Role.REQUIRED, {"win32": "pnpm.exe", "posix": "pnpm"}, deps=("node",),
            source=Source("npm", "pnpm", urls={
                key: (f"https://registry.npmjs.org/@pnpm/exe.{exe}/-/exe.{exe}-{{version}}.tgz",
                      "https://registry.npmjs.org/pnpm/-/pnpm-{version}.tgz")
                for key, exe in (("linux-x64", "linux-x64"), ("linux-arm64", "linux-arm64"),
                                 ("linux-x64-musl", "linux-x64-musl"), ("linux-arm64-musl", "linux-arm64-musl"),
                                 ("linux-arm64-bionic", "android-arm64"), ("darwin-x64", "darwin-x64"),
                                 ("darwin-arm64", "darwin-arm64"), ("win32-x64", "win32-x64"),
                                 ("win32-arm64", "win32-arm64"))})),
    Package("ripgrep", Role.REQUIRED, {"win32": "rg.exe", "posix": "rg"},
            source=Source("github", "BurntSushi/ripgrep", urls={
                key: (_GH + f"ripgrep-{{version}}-{triple}",) for key, triple in (
                    ("linux-x64", "x86_64-unknown-linux-musl.tar.gz"),
                    ("linux-x64-musl", "x86_64-unknown-linux-musl.tar.gz"),
                    ("linux-arm64", "aarch64-unknown-linux-gnu.tar.gz"),
                    ("linux-arm64-musl", "aarch64-unknown-linux-musl.tar.gz"),
                    ("linux-arm64-bionic", "aarch64-unknown-linux-musl.tar.gz"),
                    ("darwin-x64", "x86_64-apple-darwin.tar.gz"),
                    ("darwin-arm64", "aarch64-apple-darwin.tar.gz"),
                    ("win32-x64", "x86_64-pc-windows-msvc.zip"),
                    ("win32-arm64", "aarch64-pc-windows-msvc.zip"))})),
    Package("ffmpeg", Role.REQUIRED, {"win32": "bin/ffmpeg.exe", "linux": "bin/ffmpeg", "darwin": "ffmpeg"}),
    Package("just", Role.OPTIONAL, {"win32": "just.exe", "posix": "just"},
            source=Source("github", "casey/just", urls={
                key: (_GH + f"just-{{version}}-{triple}",) for key, triple in (
                    ("linux-x64", "x86_64-unknown-linux-musl.tar.gz"),
                    ("linux-x64-musl", "x86_64-unknown-linux-musl.tar.gz"),
                    ("linux-arm64", "aarch64-unknown-linux-musl.tar.gz"),
                    ("linux-arm64-musl", "aarch64-unknown-linux-musl.tar.gz"),
                    ("linux-arm64-bionic", "aarch64-unknown-linux-musl.tar.gz"),
                    ("darwin-x64", "x86_64-apple-darwin.tar.gz"),
                    ("darwin-arm64", "aarch64-apple-darwin.tar.gz"),
                    ("win32-x64", "x86_64-pc-windows-msvc.zip"),
                    ("win32-arm64", "aarch64-pc-windows-msvc.zip"))})),
    Package("gh", Role.OPTIONAL, {"win32": "bin/gh.exe", "posix": "bin/gh"},
            source=Source("github", "cli/cli", tag="v{version}", urls={
                key: (_GH + f"gh_{{version}}_{plat}",) for key, plat in (
                    ("linux-x64", "linux_amd64.tar.gz"), ("linux-x64-musl", "linux_amd64.tar.gz"),
                    ("linux-arm64", "linux_arm64.tar.gz"), ("linux-arm64-musl", "linux_arm64.tar.gz"),
                    ("darwin-x64", "macOS_amd64.zip"), ("darwin-arm64", "macOS_arm64.zip"),
                    ("win32-x64", "windows_amd64.zip"), ("win32-arm64", "windows_arm64.zip"))})),
    Package("git", Role.OPTIONAL, {"win32": "cmd/git.exe"}),
    Package("chromium", Role.DEFAULT, {"win32": "chrome-win64/chrome.exe", "linux-x64": "chrome-linux64/chrome",
                                       "linux-arm64": "chrome-linux-arm64/chrome",
                                       "darwin-x64": "chrome-mac-x64/Google Chrome for Testing.app/Contents/MacOS/"
                                                     "Google Chrome for Testing",
                                       "darwin-arm64": "chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/"
                                                       "Google Chrome for Testing"},
            tree=True, on_path=False, env={"PLAYWRIGHT_BROWSERS_PATH": "{store}"},
            entry="chromium-{revision}", marker="INSTALLATION_COMPLETE"),
    Package("cua-driver", Role.DEFAULT, {"darwin": "CuaDriver.app/Contents/MacOS/cua-driver",
                                         "win32": "cua-driver.exe", "posix": "cua-driver"},
            source=Source("github", "trycua/cua", tag="cua-driver-rs-v{version}", prereleases=True, urls={
                key: (_GH + f"cua-driver-rs-{{version}}-{suffix}",) for key, suffix in (
                    ("linux-x64", "linux-x86_64-binary.tar.gz"), ("linux-arm64", "linux-arm64-binary.tar.gz"),
                    ("darwin-x64", "darwin-universal.tar.gz"), ("darwin-arm64", "darwin-universal.tar.gz"),
                    ("win32-x64", "windows-x86_64-binary.zip"), ("win32-arm64", "windows-arm64-binary.zip"))})),
    Package("bws", Role.OPTIONAL, {"win32": "bws.exe", "posix": "bws"}, tree=True),
    Package("iron-proxy", Role.OPTIONAL, {"posix": "iron-proxy"}),
    *(Package(name, Role.OPTIONAL, {"win32": "llama-server.exe", "posix": "llama-server"}, on_path=False)
      for name in ("llamacpp-cpu", "llamacpp-cuda", "llamacpp-hip", "llamacpp-metal", "llamacpp-vulkan")),
    Package("whispercpp-cpu", Role.OPTIONAL, {"win32": "whisper-cli.exe"}, on_path=False),
    Package("dmgbuild", Role.INTERNAL, {"darwin": "dmgbuild"}, on_path=False),
    Package("termux-docker", Role.OPTIONAL, {}, on_path=False),
)}


def get(name: str) -> Package:
    try:
        return PACKAGES[name]
    except KeyError:
        raise KeyError(f"unknown package {name!r}; known: {', '.join(sorted(PACKAGES))}") from None


def closure(names: list[str]) -> list[str]:
    """*names* with their dependencies, dependencies first, each once."""
    ordered: list[str] = []

    def visit(name: str) -> None:
        if name in ordered:
            return
        for dep in get(name).deps:
            visit(dep)
        ordered.append(name)

    for name in names:
        visit(name)
    return ordered
