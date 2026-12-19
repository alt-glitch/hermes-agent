"""Profile distributions: a shareable profile installed from a git repository or a folder (`main`'s
`hermes_cli/profile_distribution.py`).

A distribution is a folder with `distribution.yaml` at its root. `install` copies the paths the distribution owns
into a new profile; `update` re-reads the recorded source and replaces them again. What the user owns (memories,
sessions, `.env`, credential stores, runtime state) is never written; `config.yaml` is replaced on a fresh install
and kept on update unless asked. Owned folders are merged per authored root, so skills the user added beside the
distribution's survive an update. `cron/jobs.json` is one store of many jobs: the shipped jobs are merged by id,
new ones arrive paused. Every refusal happens before the first write, so a refused install or update leaves the
profile as it was.
"""

import contextlib
import operator
import os
import re
import shutil
import subprocess
import tempfile
import uuid
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath, PureWindowsPath

from hermes.core import fs
from hermes.core import home as homes
from hermes.core.config import yaml
from hermes.core.json import JsonObject, JsonValue
from hermes.core.profiles import names
from hermes.core.profiles.clone import PROFILE_DIRS
from hermes.core.profiles.private import credential_store, holds_credential_store

MANIFEST = "distribution.yaml"
ENV_TEMPLATE = ".env.template"
ENV_EXAMPLE = ".env.EXAMPLE"
# Where a directory being replaced is staged and its old copy parked (skill scans skip it: `main`'s DIST_SWAP_DIR).
SWAP_DIR = ".hermes-dist-swap"
# What a distribution never writes, whatever it ships: the user's data and the installation's runtime (`main`'s
# DEFAULT_EXPORT_EXCLUDE_ROOT plus the distribution's own additions).
USER_OWNED = frozenset({
    "hermes-agent", ".worktrees", "profiles", "bin", "node_modules", ".hermes-runtime", "node",
    "state.db", "state.db-shm", "state.db-wal", "hermes_state.db", "response_store.db", "response_store.db-shm",
    "response_store.db-wal", "gateway.pid", "gateway_state.json", "processes.json", "auth.json", ".env", "auth.lock",
    "active_profile", ".update_check", "source-checks", "errors.log", ".hermes_history", "image_cache", "audio_cache",
    "document_cache", "browser_screenshots", "checkpoints", "sandboxes", "logs", "installs", "tools", "cache",
    "memories", "sessions", "plans", "workspace", "home", "backups", "local",
})
CRON_STORE = ("cron", "jobs.json")
PAUSED = "Installed from a profile distribution; review it, then resume."


class DistributionError(Exception):
    """An install or update refused or failed; the message is `main`'s."""


@dataclass(frozen=True, slots=True)
class EnvRequirement:
    name: str
    description: str
    required: bool
    default: JsonValue

    def to_json(self) -> JsonObject:
        out: JsonObject = {"name": self.name, "description": self.description}
        if not self.required:
            out["required"] = False
        if self.default is not None:
            out["default"] = self.default
        return out


@dataclass(frozen=True, slots=True)
class Manifest:
    name: str
    version: str
    description: str
    hermes_requires: str
    author: str
    license: str
    env_requires: tuple[EnvRequirement, ...]
    distribution_owned: tuple[str, ...]
    source: str          # where it was installed from, so `update` can read it again
    installed_at: str    # ISO-8601 UTC, written on install and update

    def to_json(self) -> JsonObject:
        """The manifest as written, in `main`'s key order, empty fields left out."""
        out: JsonObject = {"name": self.name, "version": self.version}
        optional: tuple[tuple[str, JsonValue], ...] = (
            ("description", self.description), ("hermes_requires", self.hermes_requires), ("author", self.author),
            ("license", self.license), ("env_requires", [e.to_json() for e in self.env_requires]),
            ("distribution_owned", list(self.distribution_owned)), ("source", self.source),
            ("installed_at", self.installed_at))
        out.update((key, value) for key, value in optional if value)
        return out


def _text(data: Mapping[str, JsonValue], key: str, default: str = "") -> str:
    return str(data.get(key) or default)   # main's reading: a missing or empty value is the default


def _requirement(entry: JsonValue) -> EnvRequirement:
    if not isinstance(entry, dict):
        raise DistributionError(f"env_requires entry must be a mapping, got {type(entry).__name__}")
    name = _text(entry, "name").strip()
    if not name:
        raise DistributionError("env_requires entry missing 'name'")
    return EnvRequirement(name, _text(entry, "description"), bool(entry.get("required", True)), entry.get("default"))


def parse(data: JsonValue) -> Manifest:
    """A manifest from the parsed YAML; `DistributionError` in `main`'s words when it is not one."""
    if not isinstance(data, dict):
        raise DistributionError(f"{MANIFEST} must be a mapping, got {type(data).__name__}")
    name = _text(data, "name").strip()
    if not name:
        raise DistributionError(f"{MANIFEST} missing 'name'")
    env = data.get("env_requires") or []
    if not isinstance(env, list):
        raise DistributionError("env_requires must be a list")
    owned = data.get("distribution_owned") or []
    if not isinstance(owned, list):
        raise DistributionError("distribution_owned must be a list")
    return Manifest(name, _text(data, "version", "0.1.0"), _text(data, "description"), _text(data, "hermes_requires"),
                    _text(data, "author"), _text(data, "license"), tuple(_requirement(e) for e in env),
                    tuple(str(p).strip().strip("/") for p in owned if str(p).strip()), _text(data, "source"),
                    _text(data, "installed_at"))


def read(home: Path) -> Manifest | None:
    """The profile's manifest; None when it is not a distribution."""
    path = home / MANIFEST
    if not path.is_file():
        return None
    try:
        data: JsonValue = yaml.parse(path.read_bytes().decode("utf-8-sig"))
    except yaml.NotAMapping as other:
        data = other.value   # a list or a scalar: refused by `parse` in main's words
    except (OSError, UnicodeDecodeError, yaml.YamlError) as error:
        raise DistributionError(f"Failed to parse {path}: {error}") from error
    return parse(data or {})


def _write_manifest(home: Path, manifest: Manifest) -> None:
    """Atomically: a torn manifest would read as "not a distribution" and demote the profile. A new file is
    world-readable (it is a shareable descriptor, not a secret); an existing one keeps its mode."""
    path = home / MANIFEST
    fs.atomic_write(path, yaml.render(manifest.to_json()), mode=None if path.exists() else 0o644,
                    follow_symlinks=False)


# --- the version a distribution requires -------------------------------------------------------------------------

_OPERATOR = re.compile(r"^\s*(>=|<=|==|!=|>|<)\s*(.+?)\s*$")
_COMPARE = {">=": operator.ge, "<=": operator.le, "==": operator.eq, "!=": operator.ne, ">": operator.gt,
            "<": operator.lt}


def _semver(text: str) -> tuple[int, int, int]:
    """major.minor.patch; a pre-release or build suffix ("0.12.0-rc1+abc") is dropped."""
    parts = re.split(r"[-+]", text.strip().lstrip("v"), maxsplit=1)[0].split(".")
    parts += ["0"] * (3 - len(parts))
    try:
        return int(parts[0]), int(parts[1]), int(parts[2])
    except ValueError:
        raise DistributionError(f"Unparseable version: {text!r}") from None


def check_requires(spec: str, current: str) -> None:
    """Refuse when *current* does not satisfy *spec* (a bare version means `>=`)."""
    if not spec.strip():
        return
    found = _OPERATOR.match(spec)
    op, target = found.groups() if found else (">=", spec.strip())
    if not _COMPARE[op](_semver(current), _semver(target)):
        raise DistributionError(f"This distribution requires Hermes {op}{target}, but you have {current}.")


def env_template(manifest: Manifest) -> str:
    """`.env.EXAMPLE` from `env_requires`, for a distribution that ships no template."""
    lines = ["# Environment variables required by this Hermes distribution.",
             "# Copy to `.env` and fill in your own values before running.", ""]
    for need in manifest.env_requires:
        if need.description:
            lines.append(f"# {need.description}")
        value = "" if need.default is None else str(need.default)
        lines += ["# (required)", f"{need.name}={value}", ""] if need.required else \
            ["# (optional)", f"# {need.name}={value}", ""]
    return "\n".join(lines).rstrip() + "\n"


# --- staging the source --------------------------------------------------------------------------------------------

_GITHUB = re.compile(r"^github\.com/[\w.-]+/[\w.-]+/?$")


def _is_git_url(source: str) -> bool:
    """Any http(s) URL is a git repository: git is the only remote transport."""
    return (source.endswith(".git") or source.startswith(("git@", "ssh://", "git://", "http://", "https://"))
            or bool(_GITHUB.match(source)))


def _git_env(environ: Mapping[str, str]) -> dict[str, str]:
    """An environment in which git never prompts and reads no user or system configuration."""
    env = {k: v for k, v in environ.items() if not k.startswith(("GIT_", "GCM_"))}
    env.update(GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="Never", GIT_CONFIG_NOSYSTEM="1",
               GIT_CONFIG_GLOBAL=os.devnull)
    return env


def _clone(url: str, dest: Path, environ: Mapping[str, str]) -> None:
    if _GITHUB.match(url):
        url = f"https://{url.rstrip('/')}"
    try:
        done = subprocess.run(["git", "-c", f"core.hooksPath={os.devnull}", "-c",
                               "core.sshCommand=ssh -o BatchMode=yes", "clone", "--depth", "1", url, str(dest)],
                              env=_git_env(environ), capture_output=True,
                              text=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, check=False)
    except FileNotFoundError:
        raise DistributionError("git is required for git-URL installs") from None
    if done.returncode != 0:
        raise DistributionError(f"git clone failed: {(done.stderr or '').strip()}")


def _stage(source: str, workdir: Path, environ: Mapping[str, str]) -> tuple[Path, str]:
    """(the distribution's folder, where it came from): a git URL is cloned shallowly into *workdir* (its `.git`
    removed); a local folder is used in place."""
    text = source.strip()
    if _is_git_url(text):
        staged = workdir / "clone"
        _clone(text, staged, environ)
        homes.remove_tree(staged / ".git")   # whole, or the install fails: a half-deleted .git is not content
        provenance = text
        missing = f"No {MANIFEST} at the root of {text!r}. This repository is not a Hermes profile distribution."
    elif (guess := Path(text).expanduser()).is_dir():
        staged = guess.resolve()
        provenance = str(staged)
        missing = f"No {MANIFEST} in {guess}. A local-directory source must contain a distribution.yaml at its root."
    else:
        raise DistributionError(f"Cannot resolve distribution source: {source!r}. Expected a git URL (e.g. "
                                "github.com/user/repo) or a local directory.")
    if not (staged / MANIFEST).is_file():
        raise DistributionError(missing)
    for entry in staged.rglob("*"):
        if entry.is_symlink():
            raise DistributionError(f"Profile distributions cannot contain symlinks: {entry.relative_to(staged)}")
    return staged, provenance


@dataclass(frozen=True, slots=True)
class Plan:
    """What an install or update will do: shown before anything is written."""
    manifest: Manifest
    staged: Path
    provenance: str
    profile: homes.ProfileId
    target: Path
    existing: bool             # the profile already exists (an update, or --force over it)
    preserves_config: bool
    has_cron: bool

    @property
    def is_distribution(self) -> bool:
        """The existing profile was itself installed from a distribution (not a hand-built one)."""
        return (self.target / MANIFEST).is_file()


def plan(source: str, workdir: Path, store: homes.ProfileStore, environ: Mapping[str, str], version: str,
         name: str | None = None, now: datetime | None = None) -> Plan:
    """Stage *source* and say what installing it would do (`main`'s `plan_install`)."""
    staged, provenance = _stage(source, workdir, environ)
    manifest = read(staged)
    if manifest is None:
        raise DistributionError(f"No {MANIFEST} found at the distribution root — this source is not a Hermes "
                                "distribution.")
    check_requires(manifest.hermes_requires, version)
    try:
        profile = names.parse(name or manifest.name)
    except homes.InvalidProfileName as error:
        raise DistributionError(str(error)) from None
    if profile.is_default:
        raise DistributionError("Cannot install a distribution as 'default' — that is the built-in root profile "
                                "(~/.hermes).  Pass --name <name> to install under a new profile.")
    stamp = (now or datetime.now(UTC)).isoformat(timespec="seconds")
    manifest = replace(manifest, name=profile.name, source=provenance, installed_at=stamp)
    target = store.home(profile).path
    existing = target.is_dir()
    return Plan(manifest, staged, provenance, profile, target, existing, existing,
                staged.joinpath(*CRON_STORE).is_file())


# --- what the distribution owns ------------------------------------------------------------------------------------


def _parts(name: str) -> tuple[str, ...] | None:
    """Safe relative parts of a declared path; None for an absolute path, a drive, `..` or nothing."""
    posix, windows = PurePosixPath(name.replace("\\", "/")), PureWindowsPath(name)
    parts = tuple(p for p in posix.parts if p not in ("", "."))
    if not parts or posix.is_absolute() or windows.is_absolute() or windows.drive or ".." in parts:
        return None
    return parts


def _installer_owned(parts: tuple[str, ...]) -> bool:
    """Never written by a distribution: credential stores (and their copies) at any depth, runtime entries under
    `cron/`, and Hermes' bookkeeping at the top of `skills/`."""
    if credential_store(parts):
        return True
    if len(parts) < 2:
        return False
    if parts[0] == "cron":
        return parts[:2] != CRON_STORE
    return parts[0] == "skills" and len(parts) == 2 and parts[1].startswith(".")


def _owned(staged: Path, manifest: Manifest) -> Iterator[tuple[Path, tuple[str, ...]]]:
    """(source, relative parts) of everything the distribution owns: the declared paths, else (an older
    distribution with no list) the whole folder but the user's paths."""
    if not manifest.distribution_owned:
        for entry in sorted(staged.iterdir()):
            if entry.name not in USER_OWNED and not _installer_owned((entry.name,)):
                yield entry, (entry.name,)
        return
    for declared in manifest.distribution_owned:
        parts = _parts(declared)
        if parts is None or parts[0] in USER_OWNED or _installer_owned(parts):
            continue
        source = staged.joinpath(*parts)
        if source.exists():
            yield source, parts


def _container(path: Path, parts: tuple[str, ...]) -> bool:
    """A folder of roots rather than a root: under `skills/`, one with no SKILL.md in it or above it (a category);
    elsewhere, one holding no files but DESCRIPTION.md and dotfiles."""
    if not path.is_dir():
        return False
    if parts[0] == "skills":
        return not any((p / "SKILL.md").is_file() for p in (path, *path.parents[:len(parts) - 1]))
    return not any(p.is_file() and p.name != "DESCRIPTION.md" and not p.name.startswith(".") for p in path.iterdir())


def _merges(source: Path, parts: tuple[str, ...]) -> bool:
    """A top-level owned folder, a container or an ancestor of a credential store is merged per authored root,
    not replaced whole (skills the user installed into `skills/<category>/` survive; `platforms/pairing` stays)."""
    return source.is_dir() and (len(parts) == 1 or _container(source, parts) or holds_credential_store(parts))


def _refuse_link(path: Path) -> None:
    if path.is_symlink():
        raise DistributionError(f"{path} is a symlink; refusing to replace it — remove the link (or replace it with a "
                                "real directory) and re-run")


def _refuse_store_replacement(dest: Path, parts: tuple[str, ...]) -> None:
    if holds_credential_store(parts) and dest.is_dir() and not dest.is_symlink():
        raise DistributionError(f"{dest} is a directory that holds credential stores, and the distribution ships a "
                                f"file named {'/'.join(parts)}; refusing to replace it")


def _refuse_linked_containers(source: Path, dest: Path, parts: tuple[str, ...]) -> None:
    for child in sorted(source.iterdir()):
        sub = (*parts, child.name)
        if _installer_owned(sub):
            continue
        if _merges(child, sub):
            _refuse_link(dest / child.name)
            _refuse_linked_containers(child, dest / child.name, sub)
        else:
            _refuse_store_replacement(dest / child.name, sub)


def _refuse_linked_targets(target: Path, entries: list[tuple[Path, tuple[str, ...]]]) -> None:
    """Before the first write: a symlinked folder on the way to an owned path (a shared skills folder the user
    linked in) is refused rather than written through or unlinked."""
    for source, parts in entries:
        path = target
        for part in parts[:len(parts) if source.is_dir() else len(parts) - 1]:
            path = path / part
            _refuse_link(path)
        if _merges(source, parts):
            _refuse_linked_containers(source, path, parts)
        else:
            _refuse_store_replacement(path / parts[-1], parts)


# --- writing -------------------------------------------------------------------------------------------------------


def _remove(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    elif os.path.lexists(path):
        path.unlink()


def _replace(source: Path, dest: Path) -> None:
    """*dest* replaced by *source* whole. A folder is copied beside it and swapped in, so a copy that fails
    part-way leaves the old one in place."""
    if not source.is_dir():
        _remove(dest)
        shutil.copy2(source, dest)
        return
    holder = dest.parent / SWAP_DIR
    token = uuid.uuid4().hex
    staging, old = holder / f"{dest.name}.staging-{token}", holder / f"{dest.name}.old-{token}"
    holder.mkdir(exist_ok=True)
    try:
        shutil.copytree(source, staging)
        if os.path.lexists(dest):
            dest.rename(old)
        try:
            staging.rename(dest)
        except BaseException:
            if os.path.lexists(old):
                old.rename(dest)
            raise
        with contextlib.suppress(OSError):
            _remove(old)   # the new tree is in place; a locked leftover must not fail the install
    finally:
        shutil.rmtree(staging, ignore_errors=True)
        with contextlib.suppress(OSError):
            holder.rmdir()


def _real_dir(base: Path, parts: tuple[str, ...]) -> Path:
    """`base/parts` as real folders: a file in the way is replaced, a symlink is refused."""
    path = base
    for part in parts:
        path = path / part
        _refuse_link(path)
        if path.exists() and not path.is_dir():
            _remove(path)
        path.mkdir(exist_ok=True)
    return path


def _merge(source: Path, dest: Path, parts: tuple[str, ...]) -> None:
    for child in sorted(source.iterdir()):
        sub = (*parts, child.name)
        if _installer_owned(sub) or sub == CRON_STORE:
            continue
        if _merges(child, sub):
            _merge(child, _real_dir(dest, (child.name,)), sub)
        else:
            _replace(child, dest / child.name)


def _shipped_jobs(entries: list[tuple[Path, tuple[str, ...]]]) -> Path | None:
    for source, parts in entries:
        if parts == CRON_STORE:
            return source
        if parts == CRON_STORE[:1] and (source / CRON_STORE[1]).is_file():
            return source / CRON_STORE[1]
    return None


type MergeJobs = Callable[[Path, Path, str], None]
"""Merge the jobs of a shipped `jobs.json` into a profile's cron store by id, new ones paused for the given
reason; raises `ValueError` naming a job that cannot be scheduled (nothing written then)."""


def _copy(plan: Plan, target: Path, preserve_config: bool, merge_jobs: MergeJobs) -> None:
    """The owned paths of *plan* into *target* (`main`'s `_copy_dist_payload`)."""
    target.mkdir(parents=True, exist_ok=True)
    entries = list(_owned(plan.staged, plan.manifest))
    _refuse_linked_targets(target, entries)
    # First: the one step that can reject shipped content (an unschedulable job), before any file is replaced.
    if (jobs := _shipped_jobs(entries)) is not None:
        _real_dir(target, CRON_STORE[:-1])
        try:
            merge_jobs(jobs, target.joinpath(*CRON_STORE), PAUSED)
        except ValueError as error:
            raise DistributionError(f"Could not merge cron jobs into {target.joinpath(*CRON_STORE)}: {error}") \
                from None
    for source, parts in entries:
        if parts == CRON_STORE:
            continue
        if len(parts) == 1:
            if parts[0] == ENV_TEMPLATE:
                _replace(source, target / ENV_EXAMPLE)   # never shadows a real .env
                continue
            if parts[0] == "config.yaml" and preserve_config and (target / "config.yaml").exists():
                continue
        if _merges(source, parts):
            _merge(source, _real_dir(target, parts), parts)
        else:
            _replace(source, _real_dir(target, parts[:-1]) / parts[-1])
    config = target / "config.yaml"
    if config.is_file() and not config.is_symlink():
        config.chmod(config.stat().st_mode & 0o770)   # a copy carries the checkout's mode: no world access
    if plan.manifest.env_requires and not (target / ENV_EXAMPLE).exists():
        (target / ENV_EXAMPLE).write_text(env_template(plan.manifest), encoding="utf-8")
    _write_manifest(target, plan.manifest)


def install(plan: Plan, store: homes.ProfileStore, merge_jobs: MergeJobs, *, force: bool = False) -> None:
    """Install a planned distribution into a new profile (or, with *force*, over an existing one: roots it does
    not ship stay, so the user's own skills survive)."""
    if plan.existing and not force:
        raise DistributionError(f"Profile '{plan.manifest.name}' already exists at {plan.target}. Use `hermes "
                                "profile update` to upgrade in place, or pass --force to overwrite.")

    def build(folder: Path) -> None:
        for name in PROFILE_DIRS:
            (folder / name).mkdir(parents=True, exist_ok=True)
        _copy(plan, folder, False, merge_jobs)

    if plan.existing:
        build(plan.target)
    else:
        try:
            store.create(plan.profile, build)
        except homes.ProfileExists as error:
            raise DistributionError(str(error)) from None


def update(store: homes.ProfileStore, profile: homes.ProfileId, environ: Mapping[str, str], version: str,
           merge_jobs: MergeJobs, *, force_config: bool = False) -> Plan:
    """Read the installed manifest's source again and apply it: owned files replaced, user data untouched,
    `config.yaml` kept unless *force_config*."""
    target = store.home(profile).path
    if not target.is_dir():
        raise DistributionError(f"Profile '{profile}' does not exist.")
    current = read(target)
    if current is None:
        raise DistributionError(f"Profile '{profile}' is not a distribution (no {MANIFEST}). Only profiles installed "
                                "via `hermes profile install` can be updated.")
    if not current.source:
        raise DistributionError(f"Profile '{profile}' has no recorded source.  Re-install with `hermes profile "
                                "install <source> --name {canon} --force`.")
    with tempfile.TemporaryDirectory(prefix="hermes_dist_update_") as work:
        planned = replace(plan(current.source, Path(work), store, environ, version, name=profile.name),
                          preserves_config=not force_config)
        _copy(planned, planned.target, planned.preserves_config, merge_jobs)
        return planned
