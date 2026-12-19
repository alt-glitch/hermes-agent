"""The install stamp: which Hermes is installed at a root, how, and whether it is current.

- A packaged install (desktop app, Docker, Nix) ships ``install-stamp.json`` beside its code,
  written at build time. It is read as written.
- A git checkout's revision facts (HEAD, the version its tags describe, how far it is ahead of
  origin/main, its origin URL) cost a dozen git processes. `refresh` computes them once and keeps
  them in ``<hermes root>/installs/<install id>/version-stamp.json`` under a key made of cheap
  file facts (HEAD, the ref it names, origin/main, packed-refs, tags, index, shallow, config).
  Any commit, checkout, fetch or tag changes the key, so the next `read` recomputes once with
  git and every later run reads files only. The install id hashes the checkout path (PM keys the
  install's state folder the same way), so the stamp is per checkout, outside the work tree that
  the old updater's ``git stash --include-untracked`` sweeps, and outside ``.git``. When it
  cannot be written the facts are computed and used uncached.
- The two ``config.yaml`` keys a version report reads are cached in the same file, keyed by the
  file's stat, so the YAML parser (10 ms) runs only after an edit.
- The update status is the passive update check's cache, ``<home>/source-checks/<id>.json``,
  the format the old tree reads and writes. A fresh entry for this install's identity is used as
  is; a stale one is recomputed for the ``main`` channel (git, and GitHub for GitHub origins).
- Both caches are kept only for an install the home holds (its ``installs/<id>/`` folder, made by PM,
  the installers and `hermes update`): a report run against any other home writes nothing into it.

`hermes update` and the installers call `refresh` after they move or create a checkout.
"""

import json
import os
import re
import signal
import time
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple

from hermes.core import fs
from hermes.core.platform import managed_system as managed_system

if TYPE_CHECKING:
    import subprocess

    from hermes.core.home import Home

RELEASE_DATE = "2026.9.24"  # hermes_cli.__release_date__; the release script bumps both
OFFICIAL_REPOSITORY = "NousResearch/hermes-agent"
UPDATE_MECHANISMS = ("self", "app-installer", "electron-updater", "external", "microsoft-store")
NO_COUNT = -1  # an update exists but its distance is unknown
NIX_UPDATE_MESSAGE = (
    "Update Hermes through the Nix source that installed it "
    "(e.g. nix profile upgrade, or update your flake input and rebuild with nixos-rebuild or home-manager switch)"
)
_UPDATE_COMMANDS = {"docker": "docker pull nousresearch/hermes-agent:latest", "apt": "pkg upgrade hermes-agent"}
#: `main`'s text for `hermes update` inside the published image (hermes_cli/config.py), carried as is.
DOCKER_MESSAGE = """\
✗ ``hermes update`` doesn't apply inside the Docker container.

Hermes Agent runs as a published image (nousresearch/hermes-agent), not a
git checkout — the container has no working tree to pull into.  Update by
pulling a fresh image and restarting your container instead:

  docker pull nousresearch/hermes-agent:latest
  # then restart whatever started the container, e.g.:
  docker compose up -d --force-recreate hermes-agent
  # or, for ad-hoc runs, exit the current container and `docker run` again

Verify the new version after restart:
  docker run --rm nousresearch/hermes-agent:latest --version

Notes:
  • If you pinned a specific tag (e.g. ``:v0.14.0``) the ``:latest`` tag
    won't move your container — pull the newer tag you actually want, or
    switch to ``:latest`` / ``:main`` for rolling updates.  See available
    tags at https://hub.docker.com/r/nousresearch/hermes-agent/tags
  • On a ``-desktop`` tag (the one carrying Bot Screen)?  Keep the suffix:
    the unsuffixed image has no Xvnc/Xfce and no sudo to add them, so
    pulling it stops the bots' screens from starting.
  • Your config and session history live under ``$HERMES_HOME`` (``/opt/data``
    in the container, typically bind-mounted from the host) and persist
    across image upgrades — re-pulling doesn't lose any state.
  • Running a fork?  Build your own image with this repo's ``Dockerfile``
    and replace the ``docker pull`` step with your build/push pipeline."""
_METHODS = frozenset({"apt", "docker", "nix", "nixos", "home-manager", "git", "unknown"})
_DESKTOP_MECHANISMS = ("electron-updater", "app-installer", "microsoft-store")
_CHECK_TTL, _FAILED_CHECK_TTL = 24 * 3600, 3600
# Patterns, not compiled objects: `re` compiles each on first use, so a start that never needs
# one pays nothing for it.
_CORE = r"(?:0|[1-9]\d{0,2})\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)"
STABLE_TAG = rf"v{_CORE}"
CANARY_TAG = rf"canary\.20\d{{6}}T\d{{6}}Z-v{_CORE}"
_CHANNEL = r"(?a:[a-z0-9]+(?:-[a-z0-9]+)*)"
_RESERVED = frozenset({"con", "prn", "aux", "nul", *(f"{d}{i}" for d in ("com", "lpt") for i in range(1, 10))})
_GITHUB_ORIGIN = (
    r"(?i:(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)"
    r"([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)?/?)"
)
_SHA = r"[0-9a-fA-F]{40}"


class Checkout(NamedTuple):
    """What git reports about a checkout, as of the file facts it was computed from."""

    head: str | None = None
    branch: str | None = None  # `rev-parse --abbrev-ref HEAD`; "HEAD" when detached
    origin: str = ""  # `remote get-url origin`
    official: bool = False  # the config file's remote.origin.url names the official repository
    upstream: str | None = None  # origin/main and HEAD as `rev-parse --short=8` spells them
    local: str | None = None
    ahead: int = 0
    version: str = "unknown"  # the version the checkout's tags describe; `.dirty` as of computing


class Settings(NamedTuple):
    """The config.yaml keys a version report reads, from one file."""

    readable: bool = True
    channel: str | None = None  # update.installs.<id>.channel, when it is a valid channel name
    bad_channel: bool = False
    checks_off: bool = False  # updates.check is false, or `updates` is no mapping (no status either way)


class Install(NamedTuple):
    root: str  # real path of the code tree
    id: str
    stamp_dir: str  # where install-stamp.json is read: the root, or a Nix wrapper's HERMES_INSTALL_ROOT
    packaged: Mapping[str, Any]  # install-stamp.json; {} when absent or unreadable
    checkout: Checkout | None  # the repo serving revision facts: the root, else <home>/hermes-agent
    root_is_checkout: bool
    method: str


def _executing_payload(package: Path) -> str | None:
    if package.parent.name == "site-packages":
        from pm import Layout

        payload = Layout.resolve().payload
        if payload and package.is_relative_to(payload / "venv"):
            return str(payload)
    return None


def executing_root() -> str:
    """The executing code's checkout, or its enclosing self-contained runtime."""
    package = Path(__file__).resolve().parents[1]  # src/hermes/services/install.py
    return _executing_payload(package) or str(package.parent.parent)


def install_id(root: str) -> str:
    try:
        from _sha2 import sha256  # ty: ignore[import-not-found] -- the builtin: hashlib's OpenSSL import costs ~1 ms
    except ImportError:
        from hashlib import sha256
    return sha256(os.path.realpath(root).encode()).hexdigest()[:16]


def _read(path: str) -> str | None:
    try:
        with open(path, "rb") as handle:
            return handle.read().decode("utf-8", "replace")
    except OSError:
        return None


def _stat(path: str) -> list[int] | None:
    try:
        st = os.stat(path)
    except OSError:
        return None
    return [st.st_mtime_ns, st.st_ctime_ns, st.st_size, st.st_ino]


def _git_dirs(root: str) -> tuple[str, str] | None:
    """(this worktree's git dir, the common git dir), read from disk; None when *root* is no checkout."""
    dot = os.path.join(root, ".git")
    if os.path.isdir(dot):
        gitdir = dot
    else:
        text = (_read(dot) or "").lstrip("\ufeff").strip()
        if not text.startswith("gitdir:"):
            return None
        gitdir = os.path.join(root, text[len("gitdir:") :].strip())
    common = (_read(os.path.join(gitdir, "commondir")) or "").strip()
    return os.path.normpath(gitdir), os.path.normpath(os.path.join(gitdir, common) if common else gitdir)


def facts_key(repo: str) -> list[Any]:
    """The file facts every git-derived fact of *repo* depends on (a change means recompute)."""
    dirs = _git_dirs(repo)
    if dirs is None:
        return [repo]
    gitdir, common = dirs
    head = _read(os.path.join(gitdir, "HEAD")) or ""
    named = head[4:].strip() if head.startswith("ref:") else ""
    return [
        repo,
        gitdir,
        common,
        head,
        named and _read(os.path.join(common, named)),
        _read(os.path.join(common, "refs", "remotes", "origin", "main")),
        *(
            _stat(os.path.join(common, *p))
            for p in (("packed-refs",), ("refs", "tags"), ("shallow",), ("config",), ("reftable", "tables.list"))
        ),
        _stat(os.path.join(gitdir, "index")),
    ]


class _Git:
    """Read-only git in one checkout: stdout of a successful command, else None. `lost` records
    a command that could not run or timed out: its None is no fact about the checkout."""

    def __init__(self, cwd: str) -> None:
        self.cwd, self.lost = cwd, False
        self.env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith(
                (
                    "GIT_DIR",
                    "GIT_WORK_TREE",
                    "GIT_COMMON_DIR",
                    "GIT_INDEX_FILE",
                    "GIT_OBJECT_DIRECTORY",
                    "GIT_NAMESPACE",
                )
            )
        }
        # No prompt, no lock taken by a probe, no lazy fetch from a partial clone's promisor.
        self.env.update(GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="Never", GIT_OPTIONAL_LOCKS="0", GIT_NO_LAZY_FETCH="1")

    def run(self, *args: str, timeout: float = 5) -> tuple[int, str]:
        return self.run_program("git", *args, timeout=timeout)

    def run_program(self, *argv: str, timeout: float) -> tuple[int, str]:
        """*argv* in a process group of its own; at the deadline the whole group ends. `git ls-remote` forks
        `git remote-http(s)`, which a timeout that killed only `git` left running (`main` 605037755a)."""
        import subprocess

        try:
            child = subprocess.Popen(
                argv,
                cwd=self.cwd,
                env=self.env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                start_new_session=True,
            )
        except OSError:
            self.lost = True
            return -1, ""
        try:
            out, _ = child.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            self._end(child)
            self.lost = True
            return -1, ""
        except BaseException:
            # Ctrl+C or an exit mid-probe: the group no longer gets the terminal's SIGINT (its own session).
            self._end(child)
            raise
        return child.returncode, (out or "").strip()

    @staticmethod
    def _end(child: subprocess.Popen[str]) -> None:
        if os.name == "nt":
            child.kill()
        else:
            os.killpg(child.pid, signal.SIGKILL)  # its own group (start_new_session), never ours
        child.communicate()

    def __call__(self, *args: str) -> str | None:
        code, out = self.run(*args)
        return out if code == 0 and out else None


def _nonnegative(value: str | None) -> int | None:
    try:
        parsed = int(value or "")
    except ValueError:
        return None
    return parsed if parsed >= 0 else None


def derived_version(base: str, distance: int | None, dirty: bool = False, short: str | None = None) -> str:
    if distance and distance > 0:
        suffix = f"{distance}.g{short}" if short else str(distance)
        return f"{base}+{suffix}{'.dirty' if dirty and short else ''}"
    return f"{base}+?" if dirty and distance is None else base


def _calver_release(git: _Git) -> tuple[str, int] | None:
    """The version the nearest CalVer tag (`vYYYY.M.D`) shipped in its pyproject, and the distance."""
    import tomllib

    described = git("describe", "--tags", "--long", "--match", "v2[0-9][0-9][0-9].*", "HEAD")
    if not described:
        return None
    tag, count, _ = described.rsplit("-", 2)
    try:
        project = tomllib.loads(git("show", f"{tag}:pyproject.toml") or "").get("project", {})
    except tomllib.TOMLDecodeError:
        return None
    version = project.get("version") if isinstance(project, dict) else None
    distance = _nonnegative(count)
    if distance is None or not isinstance(version, str) or not re.fullmatch(STABLE_TAG, f"v{version}"):
        return None
    return version, distance


def _git_version(git: _Git) -> str:
    code, status = git.run("--no-optional-locks", "status", "--porcelain", "-uno", timeout=3)
    dirty = code == 0 and bool(status)
    releases = [
        t[1:]
        for t in (git("tag", "--merged", "HEAD", "--list", "v[0-9]*") or "").splitlines()
        if re.fullmatch(STABLE_TAG, t)
    ]
    if releases:
        base = max(releases, key=lambda v: tuple(int(p) for p in v.split(".")))
        distance = _nonnegative(git("rev-list", "--count", f"v{base}..HEAD"))
    else:
        base, distance = _calver_release(git) or ("unknown", None)
    short = git("rev-parse", "--short=7", "HEAD")
    if base == "unknown" and short:
        return f"git.{short}{'.dirty' if dirty else ''}"
    return derived_version(base, distance, dirty, short)


def official_origin(repo: str) -> bool:
    """remote.origin.url in the common git config names the official repository (file read, no git)."""
    dirs = _git_dirs(repo)
    in_origin = False
    for line in (_read(os.path.join(dirs[1], "config")) or "").lstrip("\ufeff").splitlines() if dirs else ():
        text = line.strip()
        if text.startswith("["):
            in_origin = text == '[remote "origin"]'
        elif in_origin and text.partition("=")[0].strip() == "url":
            match = re.fullmatch(_GITHUB_ORIGIN, text.partition("=")[2].strip())
            return bool(match) and match[1].lower() == OFFICIAL_REPOSITORY.lower()
    return False


def compute_checkout(repo: str) -> tuple[Checkout, bool]:
    """The checkout's facts, and whether they may be cached (a git that timed out or could not
    start would otherwise pin its missing answers until the checkout next changes)."""
    git = _Git(repo)
    upstream, local = git("rev-parse", "--short=8", "origin/main"), git("rev-parse", "--short=8", "HEAD")
    ahead = _nonnegative(git("rev-list", "--count", "origin/main..HEAD")) if upstream and local else 0
    facts = Checkout(
        git("rev-parse", "HEAD"),
        git("rev-parse", "--abbrev-ref", "HEAD"),
        git("remote", "get-url", "origin") or "",
        official_origin(repo),
        upstream,
        local,
        ahead or 0,
        _git_version(git),
    )
    return facts, not git.lost


def compute_settings(path: str, iid: str) -> tuple[Settings, bool]:
    return _settings(path, iid), True


def _settings(path: str, iid: str) -> Settings:
    try:
        text = fs.read_text_tolerant(path)
    except FileNotFoundError:
        return Settings()
    except OSError:
        return Settings(readable=False)
    from hermes.core.config import yaml

    try:
        data = yaml.parse(text)
    except yaml.NotAMapping as error:
        if error.value is not None:
            return Settings(readable=False)
        data = {}
    except yaml.YamlError:
        return Settings(readable=False)
    update = data.get("update")
    installs = update.get("installs") if isinstance(update, dict) else None
    record = installs.get(iid) if isinstance(installs, dict) else None
    raw = record.get("channel") if isinstance(record, dict) else None
    updates = data.get("updates")
    checks_off = not isinstance(updates or {}, dict) or (updates or {}).get("check") is False
    good = raw if valid_channel(raw) else None
    return Settings(True, good, raw is not None and good is None, checks_off)


def valid_channel(value: object) -> bool:
    return (
        isinstance(value, str) and bool(re.fullmatch(_CHANNEL, value)) and len(value) <= 32 and value not in _RESERVED
    )


class Stamp:
    """The cached facts of one install, loaded once and written back only when something changed."""

    def __init__(self, path: str | None) -> None:
        self.path, self.changed = path, False
        self.data = _json_dict(path) if path else {}

    def get(self, section: str, key: list[Any], compute: Any, kind: type, force: bool = False) -> Any:
        """The facts cached under *key*, else `compute()`'s. The caller takes the key before
        computing, so a change racing the computation leaves a key that no longer matches."""
        entry = self.data.get(section)
        if not force and isinstance(entry, list) and len(entry) == 2 and entry[0] == key:
            try:
                return kind(**entry[1])
            except TypeError:
                pass  # written by another version of this module: recompute
        value, keep = compute()
        if keep:
            self.data[section] = [key, value._asdict()]
            self.changed = True
        return value

    def save(self, *, create: bool = False) -> None:
        """Keep the changed facts in the install's folder. A report keeps them only where the install's
        folder already is (PM, the installers and `hermes update` make it): run against a home this root
        is not installed in, it writes nothing. *create*: the caller installed or moved the root."""
        if not (self.changed and self.path):
            return
        try:
            if create:
                os.makedirs(os.path.dirname(self.path), exist_ok=True)
            elif not os.path.isdir(os.path.dirname(self.path)):
                return
            fs.write_json(self.path, self.data, indent=None)
        except OSError:
            pass  # a read-only home or install state: the facts were computed and used uncached


def stamp_path(root: str, home: Home) -> str | None:
    """Where *root*'s stamp lives under *home*'s Hermes root; None when that root does not exist
    (a version report never creates a home)."""
    return (
        os.path.join(home.root, "installs", install_id(root), "version-stamp.json")
        if os.path.isdir(home.root)
        else None
    )


def _json_dict(path: str) -> dict[str, Any]:
    """A JSON object file, or {} when it is missing, unreadable, corrupt or not an object."""
    try:
        data = fs.read_json(path)
    except OSError:
        return {}
    return data if isinstance(data, dict) else {}


def read_packaged(stamp_dir: str) -> dict[str, Any]:
    return _json_dict(os.path.join(stamp_dir, "install-stamp.json"))


def _runtime_stamp(root: str) -> dict[str, Any]:
    """Older sealed runtimes only have manifest.json. Never borrow a checkout's identity."""
    commit = _json_dict(os.path.join(root, "manifest.json")).get("commit")
    stamp = read_packaged(root)
    if (stamp.get("payload") == "runtime" and stamp.get("updateMechanism") == "external"
            and stamp.get("commit") == commit and stamp.get("displayVersion")):
        return stamp
    fallback = {"distribution": "runtime", "payload": "runtime", "updateMechanism": "external"}
    if isinstance(commit, str) and re.fullmatch(_SHA, commit):
        fallback.update(source="commit-build", commit=commit, displayVersion=f"git.{commit[:7]}")
    return fallback


def _method_file(path: str) -> str | None:
    method = (_read(path) or "").lstrip("\ufeff").strip().lower()
    return method if method in _METHODS else None


def install_method(root: str, home: Home, environ: Mapping[str, str]) -> str:
    """The code-scoped stamp, the legacy home stamp, the managed marker, /nix/store, .git, unknown."""
    method = _method_file(os.path.join(root, ".install_method"))
    if method:
        return method
    method = _method_file(str(home / ".install_method"))
    if method and method != "docker":
        return method
    if method == "docker":
        from hermes.core import platform

        if platform.container_in(environ):  # a home shared with a container must not stamp the host
            return method
    managed = managed_system(home, environ)
    if managed:
        return managed.lower().replace(" ", "-")
    if os.path.realpath(root).startswith("/nix/store/"):
        return "nix"
    return "git" if _git_dirs(root) else "unknown"


NIX_METHODS = frozenset({"nix", "nixos", "home-manager"})


def method_update_command(method: str) -> str:
    """`main`'s `recommended_update_command_for_method`: Nix's guidance, the image's or Termux's own command,
    else `hermes update`."""
    return NIX_UPDATE_MESSAGE if method in NIX_METHODS else _UPDATE_COMMANDS.get(method, "hermes update")


def update_command(install: Install, home: Home, environ: Mapping[str, str]) -> str:
    method = install.method
    if managed_system(home, environ) in ("nixos", "home-manager") or method in ("nix", "nixos", "home-manager"):
        return NIX_UPDATE_MESSAGE
    if method == "runtime":
        return "Replace this package with a newer release from the same source."
    return _UPDATE_COMMANDS.get(method, "hermes update")


def update_refusal(install: Install, home: Home, environ: Mapping[str, str]) -> str | None:
    """Why `hermes update` does not apply to this install and what updates it instead; None for a git
    checkout, which it updates. The command line prints it, and a chat's `/update` answers with it. `main`'s
    order and texts: a managed install (format_managed_message), the image, a steward's own command, else a
    tree that is no git checkout is reinstalled (update_cmd._prepare_git_command)."""
    managed = managed_system(home, environ)
    if managed is not None:
        return (f"Cannot update Hermes Agent: this Hermes installation is managed by {managed}.\n"
                "Use your package manager to upgrade or reinstall Hermes.")
    if install.method == "docker":
        return DOCKER_MESSAGE
    if install.method == "git" and install.root_is_checkout:
        return None
    command = update_command(install, home, environ)
    if command != "hermes update":
        return f"✗ `hermes update` does not apply to this install ({install.method}). Update it with:\n  {command}"
    return ("✗ Not a git repository. Please reinstall:\n"
            "  curl -fsSL https://hermes-agent.nousresearch.com/install.sh | bash")


def _load(root: str, home: Home, environ: Mapping[str, str], force: bool) -> tuple[Install, Stamp]:
    root = os.path.realpath(root)
    stamp = Stamp(stamp_path(root, home))
    root_is_checkout = os.path.exists(os.path.join(root, ".git"))
    repo = root if root_is_checkout else str(home / "hermes-agent")
    runtime = not root_is_checkout and root == _executing_payload(Path(__file__).resolve().parents[1])
    stamp_dir = root if runtime else environ.get("HERMES_INSTALL_ROOT") or root
    packaged = _runtime_stamp(root) if runtime else read_packaged(stamp_dir)
    checkout = None
    if not runtime and (root_is_checkout or os.path.exists(os.path.join(repo, ".git"))):
        checkout = stamp.get("git", facts_key(repo), lambda: compute_checkout(repo), Checkout, force)
    if runtime:
        # A shared home can contain an older checkout's .install_method.
        method = _method_file(os.path.join(root, ".install_method")) or "runtime"
    else:
        method = install_method(root, home, environ)
    install = Install(
        root,
        install_id(root),
        stamp_dir,
        packaged,
        checkout,
        root_is_checkout,
        method,
    )
    return install, stamp


def read(root: str, home: Home, environ: Mapping[str, str]) -> tuple[Install, Stamp]:
    """The install at *root*: files only while the stamp's key holds, git once after it moved.
    The caller saves the returned stamp once it has read the settings it needs."""
    return _load(root, home, environ, force=False)


def refresh(root: str, home: Home, environ: Mapping[str, str]) -> Install:
    """Recompute *root*'s git facts now and write the stamp. `hermes update` calls it after moving
    the checkout and the installers after cloning, so no later start pays the git cost."""
    install, stamp = _load(root, home, environ, force=True)
    stamp.save(create=True)
    return install


def settings(stamp: Stamp, path: str, iid: str) -> Settings:
    return stamp.get(f"config:{path}", [_stat(path)], lambda: compute_settings(path, iid), Settings)


def version(install: Install) -> tuple[str, str | None]:
    """(derived version, commit): a sound install stamp's, else the checkout's, else unknown."""
    data = install.packaged
    commit = data.get("commit") or None
    sound = (
        "commit" in data
        and data.get("updateMechanism") in UPDATE_MECHANISMS
        and data.get("payload") != "light"
        and isinstance(commit, str)
        and set(commit) != {"0"}
    )
    if sound and data.get("source") == "git" and os.path.exists(os.path.join(install.stamp_dir, ".git")):
        live = install.checkout.head if install.checkout and install.root_is_checkout else None
        sound = not live or live == commit
    if sound:
        return str(data.get("displayVersion") or data.get("baseVersion") or "unknown"), commit
    if install.checkout:
        return install.checkout.version, install.checkout.head
    return "unknown", None


def package_channel(stamp: Mapping[str, Any]) -> bool:
    return (
        stamp.get("payload") in ("bundled", "light", "runtime") or stamp.get("updateMechanism") in _DESKTOP_MECHANISMS
    )


def default_channel(install: Install) -> str:
    """Raises ValueError for a channel build without a valid baked channel."""
    stamp = install.packaged
    if not package_channel(stamp):
        return "stable" if install.root_is_checkout and install.checkout and install.checkout.official else "main"
    if stamp.get("source") == "channel-build":
        request = stamp.get("channelBuild")
        name = request.get("channel") if isinstance(request, dict) else None
        if not valid_channel(name):
            raise ValueError("Channel bundle has no valid baked subscription")
        return str(name)
    tag = stamp.get("tag")
    return "canary" if isinstance(tag, str) and re.fullmatch(CANARY_TAG, tag.strip()) else "stable"


def channel(install: Install, config: Settings) -> str:
    """The update channel this install follows. Raises ValueError for an unreadable config or an
    invalid channel name, as the old reader did (a report then names no channel)."""
    if not config.readable:
        raise ValueError("config.yaml cannot be read")
    if package_channel(install.packaged):
        return default_channel(install)
    if config.bad_channel:
        raise ValueError("Invalid channel name")
    return config.channel or default_channel(install)


# --- update status ---------------------------------------------------------------------------


def update_status(install: Install, home: Home, environ: Mapping[str, str], stamp: Stamp) -> Mapping[str, Any] | None:
    """The passive update check's status for this install and home, or None when there is none to
    report: an install its own steward updates, checks turned off, a config that cannot be read,
    or a release channel whose cached status is stale (the updater resolves releases)."""
    data, embedded = install.packaged, environ.get("HERMES_REVISION") or None
    if (
        data.get("source") == "commit-build"
        or data.get("payload") in ("bundled", "light", "runtime")
        or install.method in ("docker", "apt")
        or not (embedded or install.root_is_checkout)
        or (data.get("updateMechanism") not in (None, "self") and not embedded)
    ):
        return None
    home_dir = os.path.realpath(home.path)
    profile = settings(stamp, os.path.join(home_dir, "config.yaml"), install.id)
    if not profile.readable or profile.checks_off:
        return None
    root_cfg = os.path.join(home.root, "config.yaml")
    config = profile if home_dir == os.path.realpath(home.root) else settings(stamp, root_cfg, install.id)
    try:
        chan = channel(install, config)
        forward_only = config.channel is None and chan == default_channel(install)
    except ValueError:
        return None
    co = install.checkout or Checkout()
    head, branch, origin = (embedded, None, "") if embedded else (co.head, co.branch, co.origin)
    selected = branch if branch and branch != "HEAD" else "main"
    identity = {
        "root": install.root,
        "home": home_dir,
        "head": head,
        "origin": origin,
        "branch": selected,
        "channel": chan,
        "embedded": embedded,
        "branchOverride": False,
        "channelProtocol": 4,
        "forwardOnly": forward_only,
    }
    cache = os.path.join(home_dir, "source-checks", f"{install.id}.json")
    cached, now = _json_dict(cache), time.time()
    status = cached.get("status")
    if cached.get("identity") == identity and isinstance(status, dict) and status.get("supported") is True:
        ts = cached.get("ts")
        if isinstance(ts, (int, float)) and 0 <= now - ts < (_FAILED_CHECK_TTL if status.get("error") else _CHECK_TTL):
            return status
    if chan != "main":
        return None
    match = re.fullmatch(_GITHUB_ORIGIN, origin)
    repository = OFFICIAL_REPOSITORY if embedded else (match[1] if match else None)
    status = {
        "supported": True,
        "hermesRoot": install.root,
        "behind": None,
        "commits": [],
        "currentSha": head,
        "currentBranch": branch,
        "dirty": False,
        "branch": selected,
        "fetchedAt": int(now * 1000),
    }
    _check_branch(status, _Remote(_Git(install.root), repository, embedded, origin, environ), head, selected)
    if os.path.isdir(os.path.join(home.root, "installs", install.id)):  # kept only for this home's own install
        try:
            home.mkdir("source-checks")
            fs.write_json(cache, {"identity": identity, "ts": now, "status": status})
        except OSError:
            pass  # the status is still reported; the next run checks again
    return status


class _Remote:
    """Where a checkout's branch tips are read: GitHub's API for a GitHub origin, else `git ls-remote`."""

    def __init__(
        self, git: _Git, repository: str | None, embedded: str | None, origin: str, environ: Mapping[str, str]
    ) -> None:
        self.git, self.repository, self.embedded, self.origin = git, repository, embedded, origin
        self.environ, self._token = environ, ""

    @property
    def token(self) -> str | None:
        """The env token, else the GitHub CLI's (asked once), else None for anonymous."""
        if self._token == "":
            self._token = next(
                (self.environ[n].strip() for n in ("GITHUB_TOKEN", "GH_TOKEN") if self.environ.get(n, "").strip()), None
            )
            if self._token is None:
                code, out = _Git(self.git.cwd).run_program("gh", "auth", "token", timeout=3)
                self._token = out if code == 0 and out else None
        return self._token

    def github(self, path: str, accept: str = "application/vnd.github+json") -> str:
        import urllib.error
        import urllib.request

        for token in (self.token, None) if self.token else (None,):
            headers = {"Accept": accept, "User-Agent": "hermes-update-check"}
            if token:
                headers["Authorization"] = f"Bearer {token}"
            try:
                request = urllib.request.Request(
                    f"https://api.github.com/repos/{self.repository}/{path}", headers=headers
                )
                with urllib.request.urlopen(request, timeout=10) as response:
                    return response.read(2 * 1024 * 1024).decode("utf-8-sig").strip()
            except urllib.error.HTTPError as error:
                spent = error.headers is not None and error.headers.get("x-ratelimit-remaining") == "0"
                if token is None or error.code not in (401, 403) or spent:
                    raise  # a rejected token retries anonymously; a spent quota does not
        raise AssertionError("unreachable")

    def tip(self, branch: str, remote: str) -> tuple[str | None, bool, str | None]:
        """(sha, missing, failure): `missing` only when the remote answers without the branch."""
        from urllib.parse import quote

        failure = None
        if self.repository:
            try:
                sha = self.github(f"commits/{quote(branch, safe='')}", "application/vnd.github.sha")
            except Exception as error:  # any transport or HTTP failure: fall back like the old check
                sha, failure = None, f"api.github.com: {error}"
            if re.fullmatch(_SHA, sha or ""):
                return sha, False, None
            failure = failure or "api.github.com returned no commit for the branch."
            if branch == "main" and remote == "origin":
                return None, False, failure
        code, out = self.git.run("ls-remote", "--exit-code", "--heads", remote, f"refs/heads/{branch}", timeout=10)
        sha = out.split()[0] if code == 0 and out else ""
        if re.fullmatch(_SHA, sha):
            return sha, False, None
        return (
            (None, True, None) if code == 2 else (None, False, failure or f"`git ls-remote {remote}` returned no tip.")
        )

    def unhealable(self, branch: str) -> str | None:
        """Why a branch the remote lacks keeps its pin instead of falling back to main."""
        def ok(*args: str) -> bool:
            return self.git.run(*args)[0] == 0

        local = f"refs/heads/{branch}"
        if self.embedded or not ok("rev-parse", "--verify", "--quiet", local):
            return None
        if not (
            ok("rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{branch}")
            or ok("config", "--get", f"branch.{branch}.merge")
        ):
            return "never-pushed"
        for base in ("refs/remotes/origin/main", "refs/heads/main"):
            code, out = self.git.run("cherry", base, local, timeout=10)
            if code == 0:  # cherry also counts rebase-merged commits as merged
                return "unmerged" if any(line.startswith("+") for line in out.splitlines()) else None
        return "unmerged"

    def behind(self, head: str | None, target: str) -> tuple[int, list[dict[str, Any]]]:
        if head == target:
            return 0, []
        if head is None:  # no local commit to count from
            return NO_COUNT, []
        listing = None if self.embedded else self.git("rev-list", "--no-walk", "--missing=print", target, "--")
        if (
            listing
            and not listing.startswith("?")
            and self.git.run("merge-base", "--is-ancestor", target, head)[0] == 0
        ):
            return 0, []
        if self.repository and re.fullmatch(_SHA, head) and re.fullmatch(_SHA, target):
            try:
                payload = json.loads(self.github(f"compare/{head}...{target}"))
            except Exception:  # the count is optional: an update without a count is still reported
                payload = None
            if isinstance(payload, dict):
                ahead = payload.get("ahead_by")
                if isinstance(ahead, int) and not isinstance(ahead, bool) and ahead >= 0:
                    return ahead, _commits(payload) if ahead else []
        return NO_COUNT, []


def _commits(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """The compare payload's commits, newest first, in the shape Desktop's update list reads."""
    from datetime import datetime

    rows = []
    entries = payload.get("commits")
    for entry in entries if isinstance(entries, list) else []:
        if not isinstance(entry, dict) or not isinstance(entry.get("sha"), str):
            continue
        commit = entry.get("commit") or {}
        try:
            at = int(datetime.fromisoformat((commit.get("committer") or {}).get("date") or "").timestamp() * 1000)
        except TypeError, ValueError, AttributeError:
            at = 0
        rows.append(
            {
                "sha": entry["sha"],
                "summary": str(commit.get("message", "")).split("\n", 1)[0],
                "author": str((commit.get("author") or {}).get("name", "")),
                "at": at,
            }
        )
    return rows[::-1]


def _check_branch(result: dict[str, Any], remote: _Remote, head: str | None, selected: str) -> None:
    """Compare HEAD with *selected*'s remote tip; a branch deleted upstream falls back to main."""
    if not re.fullmatch(_SHA, head or ""):
        result.update(error="head-unavailable", message="Could not read the installed revision.")
        return
    official_ssh = (
        remote.repository or ""
    ).lower() == OFFICIAL_REPOSITORY.lower() and remote.origin.lower().startswith(("git@", "ssh://"))
    # The public official repo needs no SSH credentials; a fork keeps its own origin and auth.
    where = (
        f"https://github.com/{OFFICIAL_REPOSITORY}.git"
        if remote.embedded or (official_ssh and selected != "main")
        else "origin"
    )
    target, missing, failure = remote.tip(selected, where)
    if missing and selected != "main":
        reason = remote.unhealable(selected)
        if reason:
            detail = (
                "has never been pushed"
                if reason == "never-pushed"
                else "is gone from the remote but has commits that are not in main"
            )
            result.update(
                error="branch-local-only",
                localOnly=True,
                message=f"Branch '{selected}' {detail}; keeping it instead of switching to main.",
            )
            return
        result["branch"] = "main"
        target, _, failure = remote.tip("main", where if remote.embedded else "origin")
    if target is None:
        result.update(
            error="fetch-failed",
            message=f"Could not resolve the remote branch tip: {failure}"
            if failure
            else "Could not resolve the remote branch tip.",
        )
        return
    behind, commits = remote.behind(head, target)
    result.update(commits=commits, targetSha=target, behind=behind, updateAvailable=behind != 0)
