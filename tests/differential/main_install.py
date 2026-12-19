"""A real `main` install for the upgrade-bridge tests, and a way to run commands as its user with no network.

The fixture (built once, with network, by `scripts/compat/bridge_fixture.py DIR`) holds:
- `upstream.git`: a bare repository whose `main` is `main`'s commit 770108ef16, the user's `origin`;
- `s1-pristine/{home,user,store}`: `main` installed by `main`'s own `scripts/install.sh` from `upstream.git`
  (`HERMES_HOME=home`, `HOME=user`, `HERMES_RUNTIME_DIR=store`); its launchers name `s1/` by absolute path;
- `s1/`: an empty directory, where each test's own copy of the install is mounted inside the sandbox (and its
  own copy of `upstream.git` over the fixture's, so a test's releases never reach the fixture);
- `links/`: wheels for the build backend (`setuptools`, `wheel`) that uv resolves without an index.

Where it is: `HERMES_BRIDGE_SANDBOX`, else `bridge/` beside `main`'s checkout (`HERMES_MAIN`). A run that names
`main` and has no fixture fails; a run without `main` skips, as every comparison with `main` does.

Each test works on its own copy of `s1-pristine` (`Install.fresh`), mounted over `s1/` in a private mount
namespace, so tests never share an install and two runs at once do not meet. The network is replaced by uv's
cache of this machine (`UV_CACHE_DIR`), read offline: it holds every wheel this tree's `uv.lock` names, because
this tree's own environment was built from it, and so are pnpm's store and metadata cache.
"""

import hashlib
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest

MAIN_COMMIT = "770108ef16"
REPO = Path(__file__).resolve().parents[2]


def _sandbox() -> Path | None:
    named = os.environ.get("HERMES_BRIDGE_SANDBOX")
    if named:
        return Path(named)
    main = os.environ.get("HERMES_MAIN")
    return Path(main).parent / "bridge" if main else None


SANDBOX = _sandbox()

#: What `main`'s updater and the install itself own and rewrite; everything else in the home is the user's.
NOT_USER_DATA = (
    "hermes-agent",
    "installs",
    "cache",
    "logs",
    "state-snapshots",
    "source-checks",
    "backups",
    ".hermes-update-in-progress",
    ".update_exit_code",
)


def require_fixture() -> Path:
    """The fixture's directory; skip without `main`, fail when `main` is named and the fixture is missing."""
    if SANDBOX is None:
        pytest.skip("no main install named (HERMES_MAIN or HERMES_BRIDGE_SANDBOX)")
    if not (SANDBOX / "s1-pristine").is_dir() or not (SANDBOX / "upstream.git").is_dir():
        pytest.fail(f"no main install at {SANDBOX}: build it once with `python3 scripts/compat/bridge_fixture.py "
                    f"{SANDBOX}` (needs network)")
    return SANDBOX


@dataclass(frozen=True)
class Install:
    """One test's copy of the `main` install: `home` (HERMES_HOME), `user` (HOME), `store` (the runtime)."""

    root: Path
    sandbox: Path

    @classmethod
    def fresh(cls, tmp_path: Path) -> Install:
        sandbox = require_fixture()
        root = tmp_path / "s1"
        pristine = sandbox / "s1-pristine"
        root.mkdir()
        # Real copies: `main`'s update lock refuses a hard-linked lock file. The store's entries never change.
        for part in ("home", "user"):
            subprocess.run(["cp", "-a", str(pristine / part), str(root / part)], check=True)
        subprocess.run(["cp", "-al", str(pristine / "store"), str(root / "store")], check=True)
        subprocess.run(["cp", "-a", str(sandbox / "upstream.git"), str(root / "upstream.git")], check=True)
        return cls(root, sandbox)

    @property
    def home(self) -> Path:
        return self.root / "home"

    @property
    def checkout(self) -> Path:
        return self.root / "home/hermes-agent"

    @property
    def mounted(self) -> Path:
        """Where the install's own files say it lives (inside the sandbox)."""
        return self.sandbox / "s1"

    def inside(self, path: Path) -> Path:
        """`path` (under this copy) as the sandboxed process sees it."""
        return self.mounted / path.relative_to(self.root)

    def run(self, *argv: str, timeout: float = 900) -> subprocess.CompletedProcess[str]:
        """`argv` as the install's user: this copy mounted at `s1/`, loopback only, its own pid namespace
        (whatever it starts ends with it)."""
        m = self.mounted
        env = [
            f"HOME={m}/user", f"HERMES_HOME={m}/home", f"HERMES_RUNTIME_DIR={m}/store",
            f"PLAYWRIGHT_BROWSERS_PATH={m}/store", "UV_OFFLINE=1", "UV_LINK_MODE=copy", "UV_NO_CONFIG=1",
            f"XDG_CACHE_HOME={m}/user/.cache", f"XDG_CONFIG_HOME={m}/user/.config",
            f"XDG_DATA_HOME={m}/user/.local/share", "LANG=C.UTF-8", "TERM=xterm-256color", "COLUMNS=100",
            "USER=dev", "LOGNAME=dev", "SHELL=/bin/bash", f"PATH={m}/user/.local/bin:/usr/local/bin:/usr/bin:/bin",
        ]
        env += _package_caches()
        script = 'mount --bind "$1" "$2" && mount --bind "$1/upstream.git" "$3" && ip link set lo up && ' \
                 f'shift 3 && exec unshare -U --map-user={os.getuid()} --map-group={os.getgid()} "$@"'
        return subprocess.run(
            ["unshare", "-rnmpf", "--mount-proc", "sh", "-c", script, "sh", str(self.root), str(m),
             str(self.sandbox / "upstream.git"), "env", "-i", *env, *argv],
            capture_output=True,
            text=True,
            timeout=timeout,
            stdin=subprocess.DEVNULL,
        )

    def hermes(self, *args: str, timeout: float = 900) -> subprocess.CompletedProcess[str]:
        return self.run(str(self.mounted / "user/.local/bin/hermes"), *args, timeout=timeout)

    def head(self) -> str:
        return subprocess.run(["git", "-C", str(self.checkout), "rev-parse", "HEAD"], capture_output=True,
                              text=True, check=True).stdout.strip()

    def remove(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)


def _package_caches() -> list[str]:
    """This machine's uv and pnpm caches, which built this tree's own environments: the sandbox's stand-in for
    the network. pnpm copies out of its store rather than linking, so nothing the sandbox builds is shared."""
    found = []
    if os.environ.get("UV_CACHE_DIR"):
        found.append(f"UV_CACHE_DIR={os.environ['UV_CACHE_DIR']}")
    pnpm = shutil.which("pnpm")
    if pnpm is None:  # the terminal UI's packages could not be installed offline
        pytest.fail("pnpm is not on PATH: the install's offline build needs this machine's pnpm store")
    store = subprocess.run([pnpm, "store", "path"], capture_output=True, text=True, check=True, cwd=REPO)
    cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "pnpm"
    return [*found, f"pnpm_config_store_dir={Path(store.stdout.strip()).parent}", f"pnpm_config_cache_dir={cache}",
            "pnpm_config_package_import_method=copy"]


def publish(install: Install, work: Path, *, break_lock: bool, on_top: bool = False) -> str:
    """Make this tree (its HEAD plus the working copy of the update package) the install's upstream `main`;
    `on_top`: one more commit on upstream's current `main` instead (a release after the one already installed).
    Returns the new commit's short id. Only the install's own copy of `upstream.git` changes."""
    upstream = install.root / "upstream.git"
    clone = work / "target"
    subprocess.run(["git", "clone", "-q", "--no-checkout", str(upstream), str(clone)], check=True)
    git = ["git", "-C", str(clone), "-c", "user.name=t", "-c", "user.email=t@t"]
    if on_top:
        subprocess.run([*git, "checkout", "-q", "main"], check=True)
    else:
        subprocess.run([*git, "fetch", "-q", str(REPO), "HEAD"], check=True)
        subprocess.run([*git, "checkout", "-q", "-B", "main", "FETCH_HEAD"], check=True)
    for relative in ("hermes_cli/update_completion.py", "hermes_bootstrap.py", "src/hermes/services/update"):
        source, target = REPO / relative, clone / relative
        if source.is_dir():
            shutil.rmtree(target, ignore_errors=True)
            shutil.copytree(source, target, ignore=shutil.ignore_patterns("__pycache__"))
        else:
            shutil.copy2(source, target)
    if break_lock:  # a locked wheel at a version no cache here holds: an offline user meeting new deps
        lock = clone / "uv.lock"
        text = lock.read_text(encoding="utf-8")
        text = text.replace('name = "certifi"\nversion = "2026.10.19"', 'name = "certifi"\nversion = "2099.1.1"', 1)
        lock.write_text(text.replace("certifi-2026.10.19", "certifi-2099.1.1"), encoding="utf-8")
    subprocess.run([*git, "add", "-A", "."], check=True)
    subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "test target"], check=True)
    subprocess.run([*git, "push", "-q", "-f", str(upstream), "HEAD:main"], check=True)
    return subprocess.run(
        [*git, "rev-parse", "--short=7", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()


def user_data(home: Path) -> dict[str, str]:
    digests = {}
    for path in sorted(home.rglob("*")):
        relative = path.relative_to(home)
        if relative.parts[0] in NOT_USER_DATA or not path.is_file() or path.is_symlink():
            continue
        if path.suffix in (".lock", ".pid") or path.name.endswith(("-wal", "-shm")):
            continue
        digests[str(relative)] = hashlib.sha256(path.read_bytes()).hexdigest()
    return digests


def changed(before: dict[str, str], after: dict[str, str]) -> list[str]:
    return sorted(k for k in before.keys() | after.keys() if before.get(k) != after.get(k))
