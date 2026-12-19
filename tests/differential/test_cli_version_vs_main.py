"""`hermes --version` on new code against the original code, on generated installs.

Each case is an install the baseline can run from: a sparse clone of the baseline commit (clean,
ahead of or behind its origin, both, dirty, detached, an unpushed branch, no origin, shallow,
release tags, GitHub origins) or a copy of it without `.git` carrying a packaged
`install-stamp.json` (desktop-app variants, Docker, Nix, malformed), each with a home that may
hold a channel record, `updates.check: false`, a broken config.yaml, `.install_method`, `.managed`,
a seeded update-check cache or a `-p` profile. The baseline runs that tree's own
`hermes_cli/main.py --version`; the new handler reports on the same tree with a fresh home of its
own. stdout and the exit code must match byte for byte. The network is cut for both (a dead
proxy), so a status that needs GitHub is unknown on both sides. Skipped when the baseline venv
is absent.

Disk: the session checks the baseline out once, into a reference tree whose files are made
read-only; every case's clone gets its own `.git` and index but hard links to those files, so the
~55 trees of a session cost one checkout (about 90 MB), not one each (about 4 GB). A step that
edits a tree's file replaces the link (`_rewrite`); an in-place write by either program fails on
the read-only file instead of changing every tree at once.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from main_tree import CHECKOUT, requires_main, venv

from hermes.services.install import install_id

ROOT = Path(__file__).resolve().parents[2]
BASELINE = CHECKOUT
BASELINE_COMMIT = "770108ef16638b5bbedc279ec6aa7e65e4c881f6"
VENV = venv() if CHECKOUT else Path("/nonexistent")
RUNTIME = CHECKOUT.parent / "baseline-runtime" if CHECKOUT else Path("/nonexistent")
SPARSE = ["/*", *(f"!/{d}/" for d in ("apps", "tests", "contributors", "plugin-catalog", "optional-skills",
                                      "ui-tui", "web", "skills", "evals", "website", "docs"))]
OLD_TOPS = {"hermes_cli", "hermes_constants", "hermes_platform", "agent", "tools", "gateway", "utils",
            "persistence", "pm", "cron", "cli", "run_agent", "hermes_bootstrap"}
DEAD_PROXY = "http://127.0.0.1:9"
SHA = "0123456789abcdef0123456789abcdef01234567"

pytestmark = requires_main

NEW_DRIVER = """
import os, sys
from hermes.core import home
from hermes.services import version
for line in version.report(sys.argv[1], home.resolve(os.environ, sys.argv[2] or None), os.environ):
    print(line)
old = sorted(m for m in sys.modules if m.partition(".")[0] in set(sys.argv[3].split(",")))
sys.exit(f"old modules loaded: {old}" if old else 0)
"""


def _env(home: Path, user_home: Path, extra: dict[str, str]) -> dict[str, str]:
    path = f"{RUNTIME}/python-3.14.9+20261021-linux-x64/bin:/usr/local/bin:/usr/bin:/bin"
    return {"PATH": path, "HOME": str(user_home), "LANG": "C.UTF-8", "HERMES_HOME": str(home),
            "HERMES_RUNTIME_DIR": str(RUNTIME), "HTTPS_PROXY": DEAD_PROXY, "HTTP_PROXY": DEAD_PROXY,
            "https_proxy": DEAD_PROXY, "http_proxy": DEAD_PROXY, "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com",
            **extra}


def git(*args: object, cwd: Path | None = None, env: dict[str, str] | None = None) -> str:
    done = subprocess.run(["git", *map(str, args)], cwd=cwd, env=env, capture_output=True, text=True, check=True)
    return done.stdout.strip()


@dataclass
class World:
    base: Path
    origin: Path
    env: dict[str, str]
    reference: Path  # the sparse checkout of main every clone links its files to (read-only files)
    packaged: Path | None = None

    def push_empty(self, origin: Path, count: int) -> None:
        """*count* empty commits on *origin*'s main: the code tree never changes."""
        for i in range(count):
            parent = git("-C", origin, "rev-parse", "refs/heads/main", env=self.env)
            sha = git("-C", origin, "commit-tree", f"{parent}^{{tree}}", "-p", parent, "-m", f"up {i}", env=self.env)
            git("-C", origin, "update-ref", "refs/heads/main", sha, env=self.env)

    def clone(self, name: str, *args: str, url: str | None = None) -> Path:
        """A sparse clone of main at the baseline commit, as `git checkout` would leave it: its files are hard
        links to the reference tree's (same paths, same bytes), its index is built from HEAD over them."""
        co = self.base / name
        git("clone", "-q", "--no-checkout", *args, url or self.origin, co, env=self.env)
        git("-C", co, "sparse-checkout", "set", "--no-cone", *SPARSE, env=self.env)
        assert git("-C", co, "rev-parse", "HEAD", env=self.env) == BASELINE_COMMIT
        _link_tree(self.reference, co)
        git("-C", co, "reset", "-q", env=self.env)  # the index from HEAD; the working tree is not written
        git("-C", co, "sparse-checkout", "reapply", env=self.env)  # skip-worktree bits outside the patterns
        return co

    def package(self, stamp: dict | None, method: str | None = None) -> Path:
        if self.packaged is None:
            self.packaged = self.base / "packaged"
            _link_tree(self.reference, self.packaged)
        for name, value in (("install-stamp.json", stamp and json.dumps(stamp)), (".install_method", method)):
            target = self.packaged / name
            target.unlink(missing_ok=True)
            if value is not None:
                target.write_text(value)
        return self.packaged


def _link_tree(source: Path, target: Path) -> None:
    """*source*'s working tree (not its `.git`) at *target*: new directories, every file a hard link."""
    shutil.copytree(source, target, ignore=shutil.ignore_patterns(".git"), copy_function=os.link, symlinks=True,
                    dirs_exist_ok=True)


def _rewrite(path: Path, text: str) -> None:
    """Edit a tree's file: a new file in place of the link, so no other tree sees the edit."""
    path.unlink()
    path.write_text(text)


@pytest.fixture(scope="session")
def world(tmp_path_factory: pytest.TempPathFactory) -> World:
    base = tmp_path_factory.mktemp("version")
    (base / "user").mkdir()
    env = {**os.environ, **_env(base / "unused", base / "user", {})}
    origin = base / "origin.git"
    git("clone", "-q", "--bare", "--shared", BASELINE, origin, env=env)
    for ref in git("-C", origin, "for-each-ref", "--format=%(refname)", env=env).splitlines():
        git("-C", origin, "update-ref", "-d", ref, env=env)
    git("-C", origin, "update-ref", "refs/heads/main", BASELINE_COMMIT, env=env)
    git("-C", origin, "symbolic-ref", "HEAD", "refs/heads/main", env=env)
    # Serve `--filter=blob:none` (the shallow case's clone) as asked: otherwise git sends every blob (~120 MB).
    git("-C", origin, "config", "uploadpack.allowFilter", "true", env=env)
    reference = base / "reference"
    git("clone", "-q", "--no-checkout", "--shared", origin, reference, env=env)
    git("-C", reference, "sparse-checkout", "set", "--no-cone", *SPARSE, env=env)
    git("-C", reference, "checkout", "-q", "main", env=env)
    for file in (reference / name for name in git("-C", reference, "ls-files", env=env).splitlines()):
        if file.is_file() and not file.is_symlink():
            file.chmod(file.stat().st_mode & 0o555)
    return World(base, origin, env, reference)


def _commit(co: Path, world: World, count: int) -> None:
    for i in range(count):
        git("-C", co, "commit", "-q", "--allow-empty", "-m", f"local {i}", env=world.env)


@dataclass
class Case:
    name: str
    tree: Callable[[World], Path]
    config: str = ""  # root config.yaml; "{id}" is the install id
    files: dict[str, str] = field(default_factory=dict)  # home-relative path -> text
    env: dict[str, str] = field(default_factory=dict)
    profile: str = ""
    cache: dict | None = None  # a seeded source-checks status; its identity is filled per home
    home_checkout: bool = False  # <home>/hermes-agent is a checkout (an unstamped tree falls back to it)


def _ahead_behind(ahead: int, behind: int, fetched: bool = True) -> Callable[[World], Path]:
    def build(world: World) -> Path:
        origin = Path(tempfile.mkdtemp(dir=world.base, suffix=".git"))
        origin.rmdir()
        git("clone", "-q", "--bare", "--shared", world.origin, origin, env=world.env)
        co = world.clone(origin.name.removesuffix(".git"), "--shared", url=str(origin))
        _commit(co, world, ahead)
        world.push_empty(origin, behind)
        if fetched:
            git("-C", co, "fetch", "-q", env=world.env)
        return co
    return build


def _variant(name: str, *steps: list[str], clone: tuple[str, ...] = ("--shared",), edit: str = "") -> Callable[[World], Path]:
    def build(world: World) -> Path:
        co = world.clone(name, *clone, url=f"file://{world.origin}" if "--depth" in clone else None)
        for step in steps:
            git("-C", co, *step, env=world.env)
        if edit:
            _rewrite(co / edit, (co / edit).read_text() + "\nedited\n")
        return co
    return build


def _tagged(world: World) -> Path:
    co = world.clone("tagged", "--shared")
    git("-C", co, "tag", "v0.5.0", "HEAD~4", env=world.env)
    git("-C", co, "tag", "v0.4.9", "HEAD~6", env=world.env)
    git("-C", co, "tag", "v1.0.0-rc1", "HEAD~1", env=world.env)
    _rewrite(co / "README.md", "dirty\n")
    return co


def _calver(world: World) -> Path:
    co = world.clone("calver", "--shared")
    git("-C", co, "tag", "v2026.9.1", "HEAD~2", env=world.env)
    return co


def _clone(name: str) -> Callable[[World], Path]:
    return lambda world: world.clone(name, "--shared")


def _packaged(stamp: dict | None, method: str | None = None) -> Callable[[World], Path]:
    return lambda world: world.package(stamp, method)


def _desktop(**fields: object) -> dict:
    return {"schemaVersion": 2, "commit": SHA, "distribution": "desktop-app", "updateMechanism": "electron-updater",
            "baseVersion": "1.4.0", "displayVersion": "1.4.0", "source": "ci", "payload": "bundled", **fields}


CHANNEL = "update:\n  installs:\n    {id}:\n      path: /x\n      channel: %s\n"
CASES = [
    Case("clean", _clone("clean")),
    Case("ahead", _ahead_behind(2, 0)),
    Case("behind", _ahead_behind(0, 3)),
    Case("ahead-and-behind", _ahead_behind(1, 2)),
    Case("behind-unfetched", _ahead_behind(0, 2, fetched=False)),
    Case("behind-nix-managed", _ahead_behind(0, 1), files={".managed": "nixos"}),
    Case("behind-docker-root", lambda w: _root_method(_ahead_behind(0, 1)(w), "docker")),
    Case("behind-embedded-revision", _ahead_behind(0, 1), env={"HERMES_REVISION": BASELINE_COMMIT}),
    Case("dirty", _variant("dirty", edit="README.md")),
    Case("detached", _variant("detached", ["checkout", "-q", "--detach"])),
    Case("unpushed-branch", _variant("feature", ["checkout", "-q", "-b", "feat"],
                                     ["commit", "-q", "--allow-empty", "-m", "f"])),
    Case("no-origin", _variant("noorigin", ["remote", "remove", "origin"])),
    Case("shallow", _variant("shallow", clone=("--depth", "1", "--filter=blob:none"))),
    Case("fork-origin", _variant("fork", ["remote", "set-url", "origin", "https://github.com/someone/hermes-agent.git"])),
    Case("official-origin", _variant("official", ["remote", "set-url", "origin",
                                                  "git@github.com:NousResearch/hermes-agent.git"])),
    Case("release-tags-dirty", _tagged),
    Case("calver-tag", _calver),
    Case("channel-stable", _clone("chstable"), config=CHANNEL % "stable"),
    Case("channel-main-record", _clone("chmain"), config=CHANNEL % "main"),
    Case("channel-invalid", _clone("chbad"), config=CHANNEL % "'Bad!'"),
    Case("updates-check-off", _clone("checkoff"), config="updates:\n  check: false\n"),
    Case("broken-config", _clone("broken"), config="model: [unclosed\n"),
    Case("ignore-user-config", _clone("ignore"), config=CHANNEL % "stable", env={"HERMES_IGNORE_USER_CONFIG": "1"}),
    Case("home-method-nix", _clone("mnix"), files={".install_method": "nix\n"}),
    Case("home-method-apt", _clone("mapt"), files={".install_method": "apt"}),
    Case("home-method-docker-on-host", _clone("mdocker"), files={".install_method": "docker"}),
    Case("managed-env", _clone("menv"), env={"HERMES_MANAGED": "home-manager"}),
    Case("managed-marker", _clone("mmark"), files={".managed": ""}),
    Case("profile", _clone("prof"), profile="work", config=CHANNEL % "stable",
         files={"profiles/work/config.yaml": "updates:\n  check: true\n"}),
    Case("profile-check-off", _clone("profoff"), profile="work",
         files={"profiles/work/config.yaml": "updates:\n  check: false\n"}),
    Case("cached-behind", _clone("cbehind"), cache={"behind": 4, "updateAvailable": True}),
    Case("cached-behind-profile", _clone("cprof"), profile="work", cache={"behind": 2, "updateAvailable": True},
         files={"profiles/work/config.yaml": "{}\n"}),
    Case("cached-expired", _clone("cexp"), cache={"behind": 4, "updateAvailable": True, "ts": 1}),
    Case("cached-error", _clone("cerr"), cache={"behind": None, "error": "fetch-failed"}),
    Case("cached-one-behind", _clone("cone"), cache={"behind": 1, "updateAvailable": True}),
    Case("cached-release-update", _clone("crel"), config=CHANNEL % "stable",
         cache={"behind": -1, "updateAvailable": True, "channel": "stable", "targetSha": SHA}),
    Case("cached-release-rollback", _clone("croll"), config=CHANNEL % "stable",
         cache={"behind": -1, "updateAvailable": True, "channel": "stable", "rollback": True, "sourceVersion": "0.9.1"}),
    Case("git-stamp-matching", lambda w: _with_stamp(w, "gstamp", live=True)),
    Case("git-stamp-stale", lambda w: _with_stamp(w, "gstale", live=False)),
    Case("pkg-unstamped", _packaged(None)),
    Case("pkg-desktop-commit-build", _packaged(_desktop(source="commit-build", updateMechanism="external"))),
    Case("pkg-desktop-stable", _packaged(_desktop(tag="v1.4.0"))),
    Case("pkg-desktop-canary", _packaged(_desktop(tag="canary.20261201T010203Z-v1.4.0",
                                                  displayVersion="1.4.0+canary.20261201T010203Z"))),
    Case("pkg-desktop-installer", _packaged(_desktop(payload="bootstrap", updateMechanism="self"))),
    Case("pkg-desktop-plain", _packaged(_desktop(updateMechanism="external", payload="runtime"))),
    Case("pkg-docker", _packaged({"commit": SHA, "distribution": "docker", "source": "ci", "updateMechanism": "external",
                                  "baseVersion": "1.3.2", "displayVersion": "1.3.2", "payload": "bootstrap"}, "docker")),
    Case("pkg-nix", _packaged({"commit": SHA, "distribution": "nix", "source": "nix", "updateMechanism": "external",
                               "baseVersion": "1.3.2", "displayVersion": "1.3.2+7", "distance": 7})),
    Case("pkg-nix-channel", _packaged({"commit": SHA, "distribution": "nix", "updateMechanism": "external",
                                       "baseVersion": "1.3.2"}), config=CHANNEL % "canary"),
    Case("pkg-light-payload", _packaged({"commit": SHA, "updateMechanism": "self", "payload": "light"})),
    Case("pkg-bad-mechanism", _packaged({"commit": SHA, "updateMechanism": "pip", "displayVersion": "9"})),
    Case("pkg-zero-commit", _packaged({"commit": "0" * 40, "updateMechanism": "self", "displayVersion": "9"})),
    Case("pkg-home-checkout", _packaged(None), home_checkout=True),
]


def _root_method(root: Path, method: str) -> Path:
    (root / ".install_method").write_text(method)
    return root


def _with_stamp(world: World, name: str, *, live: bool) -> Path:
    co = world.clone(name, "--shared")
    stamp = {"commit": BASELINE_COMMIT if live else SHA, "source": "git", "updateMechanism": "self",
             "baseVersion": "2.0.0", "displayVersion": "2.0.0+3", "payload": "bootstrap"}
    (co / "install-stamp.json").write_text(json.dumps(stamp))
    return co


def _home(case: Case, world: World, root: Path, side: str, *, installed: bool = True) -> Path:
    """The home *root* reports against; *installed*: the installer or `hermes update` put this root's install
    folder in it (`installs/<id>/`, PM's state), where the report keeps its cache."""
    home = world.base / "homes" / f"{case.name}-{side}"
    home.mkdir(parents=True)
    iid = install_id(str(root))
    if installed:
        (home / "installs" / iid).mkdir(parents=True)
    if case.config:
        (home / "config.yaml").write_text(case.config.replace("{id}", iid))
    for rel, text in case.files.items():
        (home / rel).parent.mkdir(parents=True, exist_ok=True)
        (home / rel).write_text(text)
    if case.home_checkout:
        git("clone", "-q", "--no-checkout", "--shared", world.origin, home / "hermes-agent", env=world.env)
    if case.cache is not None:
        _seed_cache(case, world, root, home, iid)
    return home


def _seed_cache(case: Case, world: World, root: Path, home: Path, iid: str) -> None:
    """The cache entry the old check would have written for this install and home."""
    profile_home = home / "profiles" / case.profile if case.profile else home
    channel = case.cache.get("channel", "main")
    identity = {"root": os.path.realpath(root), "home": os.path.realpath(profile_home),
                "head": git("-C", root, "rev-parse", "HEAD", env=world.env),
                "origin": git("-C", root, "remote", "get-url", "origin", env=world.env),
                "branch": "main", "channel": channel, "embedded": None, "branchOverride": False,
                "channelProtocol": 4, "forwardOnly": channel == "main"}
    status = {"supported": True, "hermesRoot": identity["root"], "commits": [], "currentSha": identity["head"],
              "currentBranch": "main", "dirty": False, **case.cache}
    (profile_home / "source-checks").mkdir(parents=True, exist_ok=True)
    ts = status.pop("ts", time.time())
    (profile_home / "source-checks" / f"{iid}.json").write_text(
        json.dumps({"identity": identity, "ts": ts, "status": status}))


def run_old(root: Path, home: Path, world: World, case: Case) -> subprocess.CompletedProcess[str]:
    argv = [VENV / "bin/python", root / "hermes_cli/main.py", *(["-p", case.profile] if case.profile else []), "--version"]
    env = _env(home, world.base / "user", {"PYTHONPATH": f"{root}:{VENV}/lib/python3.14/site-packages", **case.env})
    return subprocess.run(argv, env=env, cwd=root, capture_output=True, text=True, timeout=300, check=False)


def run_new(root: Path, home: Path, world: World, case: Case) -> subprocess.CompletedProcess[str]:
    argv = [sys.executable, "-c", NEW_DRIVER, root, case.profile, ",".join(OLD_TOPS)]
    # The rewrite installs no OpenAI SDK (its own HTTP client; REASONS.md "OpenAI SDK: Not installed"): both
    # sides read the same `openai` package, main's, so the line's reading is compared, not the two installs.
    env = _env(home, world.base / "user", {"PYTHONPATH": str(_sdk_only(world.base)), **case.env})
    return subprocess.run(argv, env=env, cwd=ROOT, capture_output=True, text=True, timeout=300, check=False)


def _sdk_only(base: Path) -> Path:
    """A directory holding only main's `openai` package (a link), for the rewrite's sys.path."""
    where = base / "sdk-only"
    if not where.exists():
        where.mkdir()
        (where / "openai").symlink_to(VENV / "lib/python3.14/site-packages/openai")
    return where


@pytest.mark.parametrize("case", CASES, ids=[c.name for c in CASES])
def test_version_matches_baseline(case: Case, world: World) -> None:
    root = case.tree(world)
    old = run_old(root, _home(case, world, root, "old"), world, case)
    new = run_new(root, _home(case, world, root, "new"), world, case)
    assert old.stdout.startswith("Hermes Agent v"), old.stderr  # the baseline really ran
    if os.environ.get("VERSION_CASES_LOG"):
        with open(os.environ["VERSION_CASES_LOG"], "a") as log:
            log.write(f"== {case.name}\n{old.stdout}")
    assert (new.returncode, new.stdout) == (old.returncode, old.stdout), new.stderr


def test_warm_stamp_runs_no_git_and_matches(world: World) -> None:
    """The second report on an unchanged checkout reads files only and says the same thing."""
    case = Case("warm", _ahead_behind(1, 1))
    root = case.tree(world)
    home = _home(case, world, root, "new")
    cold = run_new(root, home, world, case)
    audit = ("import sys\nsys.addaudithook(lambda e, a: e == 'subprocess.Popen' and sys.exit(f'spawned {a[1]}'))\n")
    warm = subprocess.run([sys.executable, "-c", audit + NEW_DRIVER, root, "", ",".join(OLD_TOPS)], cwd=ROOT,
                          env=_env(home, world.base / "user", {"PYTHONPATH": str(_sdk_only(world.base))}),
                          capture_output=True, text=True, timeout=60,
                          check=False)
    assert (warm.returncode, warm.stdout) == (0, cold.stdout), warm.stderr
    assert (home / "installs" / install_id(str(root)) / "version-stamp.json").is_file()


def test_a_report_writes_nothing_into_a_home_this_root_is_not_installed_in(world: World) -> None:
    """A checkout run against a home that holds no install of it (another machine's copy, a source checkout):
    the report computes every fact and keeps none, neither the stamp nor the update check's cache."""
    case = Case("foreign", _ahead_behind(1, 1))
    root = case.tree(world)
    home = _home(case, world, root, "new", installed=False)
    (home / "config.yaml").write_text("model: x\n")
    before = sorted(p.relative_to(home) for p in home.rglob("*"))
    first, again = run_new(root, home, world, case), run_new(root, home, world, case)
    assert first.returncode == 0 and first.stdout == again.stdout, first.stderr
    assert sorted(p.relative_to(home) for p in home.rglob("*")) == before


def test_dirty_is_as_of_the_last_refresh(world: World) -> None:
    """Intended difference: editing a tracked file shows `.dirty` once something rewrites the
    index (any git status, add, commit, checkout); the old code ran `git status` on every start."""
    case = Case("dirty-later", _clone("dirtylater"))
    root = case.tree(world)
    home = _home(case, world, root, "new")
    before = run_new(root, home, world, case).stdout
    _rewrite(root / "README.md", "edited\n")
    assert run_new(root, home, world, case).stdout == before
    git("-C", root, "add", "README.md", env=world.env)
    after = run_new(root, home, world, case).stdout
    assert after == run_old(root, _home(case, world, root, "old"), world, case).stdout
    assert ".dirty" in after.splitlines()[0]
