"""Getting a plugin's tree into a staging folder: from a local directory, a git repository or a catalog entry.

Rules learned from `main`'s fixes: a git source is `https://` or a `file://` URL the user typed (never a
GUI-supplied ssh/http URL, `12944611f0`); clones run with no credential prompt, no hooks, no submodules and
the system and user git config ignored, and record the URL with any credentials removed (`c082b01395`); a
catalog install checks out exactly the reviewed 40-hex commit; a monorepo subdirectory may not escape the
checkout; every symlink in the staged tree must resolve inside it (`42f83867f4`, `03fae2fac8`).
"""

import hashlib
import os
import re
import shutil
import stat
import subprocess
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

_SHA = re.compile(r"[0-9a-f]{40}")
_SHORTHAND = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
_CATALOG_NAME = re.compile(r"[a-z0-9_-]{1,64}")
GIT_TIMEOUT = 300.0


class FetchError(Exception):
    """The source could not be fetched; the message says why, for a person."""


@dataclass(frozen=True, slots=True)
class Source:
    """Where a plugin comes from. `kind`: `path`, `git` or `catalog`."""

    kind: str
    location: str
    revision: str = ""
    subdir: str = ""
    catalog: str = ""

    @property
    def recorded(self) -> str:
        return self.location


def parse(text: str, *, cwd: Path) -> Source:
    """The user's install argument: a directory, a git URL, `owner/repo` (GitHub) or a catalog name."""
    raw = text.strip()
    if not raw or "\0" in raw:
        raise FetchError("name a plugin source")
    if raw.startswith("catalog:"):
        # An explicit catalog selection must never resolve to a namesake working directory.
        name = raw.removeprefix("catalog:")
        if not _CATALOG_NAME.fullmatch(name):
            raise FetchError("invalid plugin catalog name")
        return Source("catalog", name, catalog=name)
    candidate = Path(os.path.expanduser(raw))
    if not candidate.is_absolute():
        candidate = cwd / candidate
    if raw.startswith((".", "/", "~")) or candidate.is_dir():
        if not candidate.is_dir():
            raise FetchError(f"{raw}: no such directory")
        return Source("path", str(candidate.resolve()))
    if raw.startswith(("https://", "file://")):
        try:
            return Source("git", scrub(raw))
        except ValueError:
            raise FetchError("invalid plugin URL") from None
    if raw.startswith(("http://", "ssh://", "git@", "git://")):
        raise FetchError(f"{raw}: plugins install over https:// only (or file:// for a repository on this machine)")
    if _SHORTHAND.fullmatch(raw):
        return Source("git", f"https://github.com/{raw}")
    if _CATALOG_NAME.fullmatch(raw):
        return Source("catalog", raw, catalog=raw)
    raise FetchError(f"{raw}: not a directory, a git URL, owner/repo or a catalog name")


def scrub(url: str) -> str:
    """*url* without user:password@ (a stored credential never reaches the install record)."""
    parts = urlsplit(url)
    if "@" not in parts.netloc:
        return url
    return urlunsplit((parts.scheme, parts.netloc.rsplit("@", 1)[1], parts.path, parts.query, parts.fragment))


def into(source: Source, staging: Path, *, timeout: float = GIT_TIMEOUT) -> tuple[Path, str]:
    """Fetch *source* into the empty folder *staging*; the plugin's tree inside it and the revision fetched."""
    if source.kind == "path":
        if staging.resolve().is_relative_to(Path(source.location).resolve()):
            raise FetchError("the source directory contains the installation destination")
        tree = staging / "tree"
        shutil.copytree(source.location, tree, symlinks=True,
                        ignore=shutil.ignore_patterns(".git", "__pycache__", "*.pyc", ".venv", "node_modules"))
        contained(tree)
        return tree, "sha256:" + digest(tree)
    checkout = staging / "checkout"
    revision = _clone(source.location, source.revision, source.subdir, checkout, timeout)
    tree = checkout
    if source.subdir:
        tree = (checkout / source.subdir).resolve()
        if not tree.is_relative_to(checkout.resolve()) or not tree.is_dir():
            raise FetchError(f"{source.subdir}: not a directory inside {source.location}")
    contained(tree)
    return tree, revision


def _git_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
               GIT_ALLOW_PROTOCOL="https:file", GIT_ASKPASS="")
    return env


def _git(args: list[str], timeout: float, cwd: Path | None = None) -> str:
    try:
        done = subprocess.run(["git", "-c", "core.hooksPath=" + os.devnull, "-c", "protocol.file.allow=always",
                               *args], cwd=cwd, env=_git_env(), capture_output=True, text=True, timeout=timeout,
                              check=False, stdin=subprocess.DEVNULL)
    except FileNotFoundError:
        raise FetchError("git is not installed; it is needed to install plugins from a repository") from None
    except subprocess.TimeoutExpired:
        raise FetchError(f"git {args[0]} timed out after {timeout:.0f} s") from None
    if done.returncode != 0:
        raise FetchError(f"git {args[0]} failed: {(done.stderr or done.stdout).strip().splitlines()[-1:]}")
    return done.stdout.strip()


def _clone(url: str, revision: str, subdir: str, checkout: Path, timeout: float) -> str:
    if revision and not _SHA.fullmatch(revision):
        raise FetchError(f"{revision}: a plugin is pinned by a full 40-character commit id")
    _git(["clone", "--quiet", "--no-checkout", "--no-recurse-submodules", url, str(checkout)], timeout)
    if revision:
        _git(["fetch", "--quiet", "--depth", "1", "origin", revision], timeout, cwd=checkout)
        target = revision
    else:
        target = "HEAD"
    if subdir:
        _git(["sparse-checkout", "set", "--no-cone", f"/{subdir.strip('/')}/"], timeout, cwd=checkout)
    _git(["checkout", "--quiet", "--detach", target], timeout, cwd=checkout)
    head = _git(["rev-parse", "HEAD"], timeout, cwd=checkout)
    if revision and head != revision:
        raise FetchError(f"checked out {head}, not the pinned {revision}")
    shutil.rmtree(checkout / ".git", ignore_errors=True)
    return head


def contained(tree: Path) -> None:
    """Refuse a tree holding a symlink that resolves outside it (TS17: identity by the resolved path)."""
    root = tree.resolve()
    for dirpath, dirnames, filenames in os.walk(tree):
        for name in [*dirnames, *filenames]:
            path = Path(dirpath) / name
            if path.is_symlink() and not path.resolve().is_relative_to(root):
                raise FetchError(f"{path.relative_to(tree)} links outside the plugin; refusing to install it")


def digest(tree: Path) -> str:
    """Bind review of a directory install to all staged bytes, including links to directories."""
    h = hashlib.sha256()
    for dirpath, dirnames, filenames in os.walk(tree):
        dirnames[:] = sorted(name for name in dirnames if name != "__pycache__")
        for name in sorted(dirnames + filenames):
            path = Path(dirpath) / name
            mode = path.lstat().st_mode
            h.update(os.fsencode(path.relative_to(tree)) + b"\0")
            if stat.S_ISLNK(mode):
                h.update(b"link\0" + os.fsencode(os.readlink(path)) + b"\0")
            elif stat.S_ISREG(mode):
                h.update(b"exec\0" if mode & 0o111 else b"file\0")
                with path.open("rb") as stream:
                    h.update(hashlib.file_digest(stream, "sha256").digest())
            elif stat.S_ISDIR(mode):
                h.update(b"dir\0")
            else:
                raise FetchError(f"unsupported file in plugin: {path.relative_to(tree)}")
    return h.hexdigest()
