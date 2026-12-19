"""What a sandbox on another machine gets of the profile home (`main` terminal_backends/file_sync.py).

A remote backend (ssh, modal, daytona, vercel_sandbox) sees none of this host's files. Before its first command, and
then before a command at most every 5 s, the profile's skills and its staged directories (`layout.SANDBOX_STAGING`:
attachments, pasted text, images and the caches a path the agent is handed may point into) are copied under
`<base>` there, at the relative paths docker mounts them at (`base` is `~/.hermes` on a machine with a home of its
own, `/root/.hermes` on modal, as `main`'s `iter_sync_files` callers pass). A file changed since its last copy is
copied again (its size and modification time differ); one removed here is removed there. A round that fails is
tried again whole next time: nothing is recorded until every file of it landed. Skills come without the trees
discovery skips (`.git`, `node_modules`, ...), and no symlink is followed out of the home.

`cache/generated` is never swept, so only its files of the last day go (`main`'s MEDIA_CACHE_MAX_AGE_HOURS).

Each command the backend runs first brings the copy up to date (`FileJobs.prepared`). When the sandbox is closed,
what was edited or written inside it comes back (`main`'s `sync_back`): a regular file whose bytes differ from what
was sent (or that is new) is written to the same place in the home when it lies under `skills/` (never in a tree
discovery skips) or in a staged directory that a file was sent into (`main`'s `mapped_dirs`: a cache directory
nothing was sent into gets nothing back), never through a link out of that directory, and never over a credential
file (those only go). A file changed on both sides takes the sandbox's version, with a warning (last write wins, as
in `main`). The skills and the staged directories come back as two archives, each built and measured inside
the sandbox first: one over `terminal.sync_back_max_bytes` is left where it is, with a warning.

Credential files go too (`main` terminal_backends/credential_files.py): the ones `terminal.credential_files` lists
and the ones a skill the conversation loaded declares (`required_credential_files`), each HERMES_HOME-relative.
None leaves the home (an absolute path, or one that ends outside it once links are followed, is refused); none is a
store the agent may not read (`.env`, `auth.json`, ...: a Google service token at the home's top excepted); and a
skill may never name Hermes' own state (config, memories, sessions, skills, ...), which an operator's list may.
"""

import base64
import hashlib
import io
import logging
import os
import posixpath
import shlex
import stat
import tarfile
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Final

from hermes_plugin.terminal import BackendError

from hermes.core import layout
from hermes.core.paths import is_within
from hermes.tools.exec.backends.contract import Backend, FileJobs, Finished
from hermes.tools.files.paths import read_block_error
from hermes.tools.knowledge.skills.catalog import EXCLUDED_DIRS
from hermes.tools.registry.types import ConversationState, ToolContext

logger = logging.getLogger(__name__)

INTERVAL: Final = 5.0                  # seconds between two rounds unless one is forced (`main`'s sync_interval)
GENERATED_AGE: Final = 24 * 3600.0     # how old a `cache/generated` file may be and still go
_GENERATED: Final = "cache/generated"
REMOTE: Final = frozenset({"ssh", "modal", "daytona", "vercel_sandbox"})   # backends that get a copy
PULL_CAP: Final = 2 * 1024 * 1024 * 1024   # bytes of archive read back (`main`'s terminal.sync_back_max_bytes)
_BEGIN, _END, _BIG = "<<hermes-pull>>", "<<end-hermes-pull>>", "<<hermes-pull-too-big>>"
_SKILLS: Final = "skills"


_REGISTERED: Final = "exec.credential_files"   # ConversationState.extra: what the conversation's skills declared
_SERVICE_TOKENS: Final = frozenset({"google_token.json", "google_client_secret.json"})
# Hermes' own state, which a skill may never send into a sandbox (`main`'s SKILL_UNMOUNTABLE_SUBPATHS: skill metadata
# can be written inside one and synced back, so honouring it would copy history, config and memories out).
_AGENT_STATE: Final = (layout.STATE_DB, "sessions", "browser-profile", "webapp", *layout.CREDENTIAL_DIRS,
                       layout.CONFIG_YAML, layout.SOUL_MD, "memories", "logs", "skills", "cron")


def _agent_state(parts: tuple[str, ...]) -> bool:
    rel = [part.lower() for part in parts]
    if rel[:1] == [os.pardir]:
        return True
    if len(rel) >= 3 and rel[0] == "profiles":
        rel = rel[2:]
    joined = "/".join(rel)
    return joined.startswith(f"{layout.STATE_DB}-") or any(
        joined == name.lower() or joined.startswith(name.lower() + "/") for name in _AGENT_STATE)


def credential(rel: str, ctx: ToolContext, *, skill: bool) -> Path | None:
    """The file *rel* names in the home when a sandbox may get it, else None (logged)."""
    home = Path(os.fspath(ctx.home))
    if not rel or os.path.isabs(rel) or not is_within(home / rel, home):
        logger.warning("credential_files: refused %r: not a path inside the profile home", rel)
        return None
    resolved = (home / rel).resolve()
    if not resolved.is_file():
        return None
    if read_block_error(rel, resolved, ctx) is not None \
            and not (resolved.parent == home.resolve() and resolved.name in _SERVICE_TOKENS):
        logger.warning("credential_files: refused %r: a credential store the agent may not read", rel)
        return None
    if skill and (_agent_state(Path(os.path.normpath(rel)).parts)
                  or _agent_state(resolved.relative_to(home.resolve()).parts)):
        logger.warning("credential_files: refused %r: Hermes' own state is not a skill's credential file", rel)
        return None
    return resolved


def register(ctx: ToolContext, declared: object) -> list[str]:
    """Take a loaded skill's `required_credential_files` (paths, or mappings with `path`/`name`) for the
    conversation's sandboxes; the ones that cannot go (absent, refused), as `main`'s `register_credential_files`."""
    missing: list[str] = []
    taken: dict[str, Path] = ctx.state.extra.setdefault(_REGISTERED, {})
    for item in declared if isinstance(declared, list) else []:
        raw = (item.get("path") or item.get("name") or "") if isinstance(item, dict) else item
        rel = raw.strip() if isinstance(raw, str) else ""
        if not rel:
            continue
        if (found := credential(rel, ctx, skill=True)) is None:
            missing.append(rel)
        else:
            taken[rel] = found
    return missing


def credentials(ctx: ToolContext) -> list[Entry]:
    """The credential files the conversation's sandboxes get now: the configured ones, then the skills'."""
    listed = ctx.config.get(("terminal", "credential_files"))
    found: dict[str, Path] = {}
    for item in listed if isinstance(listed, list) else []:
        rel = item.strip() if isinstance(item, str) else ""
        if rel and (path := credential(rel, ctx, skill=False)) is not None:
            found[Path(os.path.normpath(rel)).as_posix()] = path
    registered: dict[str, Path] = _registered(ctx.state)
    for rel, path in registered.items():
        found.setdefault(Path(os.path.normpath(rel)).as_posix(), path)
    return [Entry(path, rel) for rel, path in found.items() if path.is_file()]


def _registered(state: ConversationState) -> dict[str, Path]:
    return state.extra.get(_REGISTERED, {})


@dataclass(frozen=True, slots=True)
class Entry:
    """One file of the home, and where it goes under the sandbox's base (a relative POSIX path)."""

    host: Path
    remote: str


def _files(root: Path, skip: frozenset[str] = frozenset()) -> Iterator[Path]:
    """The regular files under *root* (no symlinks), not descending into the directories named in *skip*."""
    for directory, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in skip)
        for name in filenames:
            path = Path(directory) / name
            try:
                mode = path.lstat().st_mode
            except OSError:
                continue
            if stat.S_ISREG(mode):
                yield path


def entries(home: Path, now: float) -> list[Entry]:
    """Every file a remote sandbox gets of *home*, as of *now* (epoch seconds)."""
    found: list[Entry] = []
    skills = home / "skills"
    if skills.is_dir() and not skills.is_symlink():
        found += [Entry(path, f"skills/{path.relative_to(skills).as_posix()}")
                  for path in _files(skills, EXCLUDED_DIRS)]
    for name in layout.SANDBOX_STAGING:
        root = home / name
        if not root.is_dir() or root.is_symlink():
            continue
        for path in _files(root):
            if name == _GENERATED and path.lstat().st_mtime < now - GENERATED_AGE:
                continue
            found.append(Entry(path, f"{name}/{path.relative_to(root).as_posix()}"))
    return found


def base_for(backend: Backend) -> str:
    """Where the home's copy lives inside *backend*'s machine: under its own home, or `/root/.hermes` on modal."""
    if backend.name == "modal":
        return layout.SANDBOX_HOME
    return posixpath.join(backend.home, ".hermes") if backend.home.startswith("/") else "~/.hermes"


def _shell(path: str) -> str:
    """*path* quoted for the remote shell, a leading `~/` left for it to expand."""
    return '"$HOME"/' + shlex.quote(path[2:]) if path.startswith("~/") else shlex.quote(path)


type Signature = tuple[int, int]   # (size, mtime_ns)


class Staging:
    """The copy of one home kept in one remote sandbox."""

    def __init__(self, home: Path, backend: Backend, more: Callable[[], list[Entry]] = list, *, cap: int = PULL_CAP,
                 clock: Callable[[], float] = time.monotonic, wall: Callable[[], float] = time.time) -> None:
        self.home, self.backend, self.base, self._more, self.cap = home, backend, base_for(backend), more, cap
        self._clock, self._wall = clock, wall
        self._sent: dict[str, Signature] = {}    # remote path -> the signature of the copy that landed
        self._pushed: dict[str, str] = {}        # remote path -> sha256 of the bytes that landed
        self._upload_only: frozenset[str] = frozenset()   # remote paths of credential files: never brought back
        self._last: float | None = None
        self._lock = threading.RLock()   # one round at a time; the round's own commands pass through

    def sync(self, *, force: bool = False) -> None:
        """Copy what changed since the last round (at most one round every `INTERVAL` seconds unless *force*). A
        round that fails is logged and tried again whole before a later command; the command still runs."""
        with self._lock:
            self._round(force)

    def _round(self, force: bool) -> None:
        now = self._clock()
        if not force and self._last is not None and now - self._last < INTERVAL:
            return
        self._last = now
        current: dict[str, tuple[Path, Signature]] = {}
        more = self._more()
        self._upload_only = frozenset(entry.remote for entry in more)
        for entry in [*entries(self.home, self._wall()), *more]:
            try:
                info = entry.host.stat()
            except OSError:
                continue
            current[entry.remote] = (entry.host, (info.st_size, info.st_mtime_ns))
        changed = {remote: found for remote, found in current.items() if self._sent.get(remote) != found[1]}
        gone = sorted(set(self._sent) - set(current))
        if not changed and not gone:
            return
        digests: dict[str, str] = {}
        try:
            if changed:
                digests = self._send(changed)
            if gone:
                self._remove(gone)
        except (BackendError, OSError) as error:
            logger.warning("staging: copying the home to the %s sandbox failed (%s); trying again before the next "
                           "command", self.backend.name, error)
            return
        for remote in gone:
            del self._sent[remote]
            self._pushed.pop(remote, None)
        self._sent.update({remote: signature for remote, (_, signature) in changed.items()})
        self._pushed.update(digests)

    def _send(self, changed: dict[str, tuple[Path, Signature]]) -> dict[str, str]:
        """Copy *changed* over in one archive; the sha256 of each file sent."""
        archive, digests = io.BytesIO(), {}
        with tarfile.open(fileobj=archive, mode="w:gz") as tar:
            for remote, (host, _) in sorted(changed.items()):
                data = host.read_bytes()
                info = tarfile.TarInfo(remote)
                info.size, info.mtime, info.mode = len(data), int(host.stat().st_mtime), 0o644
                tar.addfile(info, io.BytesIO(data))
                digests[remote] = hashlib.sha256(data).hexdigest()
        base = _shell(self.base)
        self._check(self.backend.run(f"mkdir -p {base} && tar -xzf - -C {base}", cwd="/", timeout=300,
                                     stop=lambda: False, stdin=archive.getvalue()), "copy")
        return digests

    def _mapped(self) -> list[str]:
        """The staged directories something may come back into: each one a sent file (not a credential) lies in."""
        dirs = {posixpath.dirname(remote) for remote in self._pushed
                if remote not in self._upload_only and remote.split("/", 1)[0] != _SKILLS}
        return sorted(d for d in dirs if d and not any(d.startswith(other + "/") for other in dirs))

    def pull_back(self) -> int:
        """Bring back what was written inside the sandbox; how many files were written here. The skills come in one
        archive and the staged directories in another, so caches over the cap never keep the skills behind."""
        with self._lock:
            mapped = self._mapped()
            skip = [f"--exclude={shlex.quote(pattern)}" for name in sorted(EXCLUDED_DIRS)
                    for pattern in (f"{_SKILLS}/{name}", f"{_SKILLS}/*/{name}")]
            written = self._pull([_SKILLS], skip, mapped) + (self._pull(mapped, [], mapped) if mapped else 0)
            if written:
                logger.info("staging: brought back %d file(s) from the %s sandbox", written, self.backend.name)
            return written

    def _pull(self, roots: list[str], skip: list[str], mapped: list[str]) -> int:
        """Read *roots* (those that exist under the copy) back as one archive, built and measured inside the sandbox
        first: one over the cap (`terminal.sync_back_max_bytes`) is left there, as `main` leaves it."""
        names = " ".join(shlex.quote(d) for d in roots)
        script = (f"cd {_shell(self.base)} 2>/dev/null || exit 0; set --; for d in {names}; do "
                  f"[ -d \"$d\" ] && set -- \"$@\" \"$d\"; done; [ $# -gt 0 ] || exit 0; "
                  f"t=$(mktemp) || exit 1; tar -czf \"$t\" {' '.join(skip)} \"$@\" 2>/dev/null; "
                  f"s=$(wc -c < \"$t\"); if [ \"$s\" -gt {self.cap} ]; then printf '%s %s\\n' {_BIG} \"$s\"; "
                  f"else printf '%s\\n' {shlex.quote(_BEGIN)}; base64 < \"$t\" | tr -d '\\n'; "
                  f"printf '\\n%s\\n' {shlex.quote(_END)}; fi; rm -f \"$t\"")
        try:
            done = self.backend.run(script, cwd="/", timeout=120, stop=lambda: False)
        except (BackendError, OSError) as error:
            logger.warning("staging: reading the home's copy back from the %s sandbox failed (%s)",
                           self.backend.name, error)
            return 0
        text = done.output.decode("ascii", "replace")
        if (big := text.find(_BIG + " ")) >= 0:
            logger.warning("staging: %s in the %s sandbox are %s bytes of archive (terminal.sync_back_max_bytes is "
                           "%d); not brought back", ", ".join(roots), self.backend.name,
                           text[big + len(_BIG) + 1:].split()[0], self.cap)
            return 0
        start, end = text.find(_BEGIN + "\n"), text.rfind("\n" + _END)
        if done.returncode != 0 or start < 0 or end < start:
            return 0
        written = 0
        try:
            archive = base64.b64decode(text[start + len(_BEGIN) + 1:end], validate=True)
            with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
                for member in tar:
                    if member.isreg() and (body := tar.extractfile(member)) is not None:
                        written += self._take_back(member.name, body.read(), mapped)
        except (ValueError, EOFError, OSError, tarfile.TarError) as error:
            logger.warning("staging: the archive from the %s sandbox is unreadable (%s)", self.backend.name, error)
        return written

    def _root(self, rel: PurePosixPath, mapped: list[str]) -> Path | None:
        """The directory of the home *rel* (read back from the sandbox) may be written into, else None."""
        if rel.is_absolute() or ".." in rel.parts or len(rel.parts) < 2:
            return None
        if rel.parts[0] == _SKILLS:
            return None if any(part in EXCLUDED_DIRS for part in rel.parts) else self.home / _SKILLS
        remote = rel.as_posix()
        if remote in self._upload_only:
            return None
        anchor = next((d for d in mapped if remote.startswith(d + "/")), None)
        return None if anchor is None else self.home.joinpath(*PurePosixPath(anchor).parts)

    def _take_back(self, name: str, data: bytes, mapped: list[str]) -> int:
        """Write one file read back from the sandbox into the home when it may and should go there (1), else 0."""
        rel = PurePosixPath(name)
        if (root := self._root(rel, mapped)) is None:
            return 0
        remote, digest = rel.as_posix(), hashlib.sha256(data).hexdigest()
        if self._pushed.get(remote) == digest:
            return 0   # unchanged since it was sent
        target = self.home.joinpath(*rel.parts)
        if not is_within(target, root) or target.is_symlink() or target.is_dir():
            logger.warning("staging: not bringing back %s: it would land outside %s", remote, root)
            return 0
        sent = self._pushed.get(remote)
        if sent is not None and target.is_file() and hashlib.sha256(target.read_bytes()).hexdigest() != sent:
            logger.warning("staging: %s changed here and in the sandbox; keeping the sandbox's version", remote)
        target.parent.mkdir(parents=True, exist_ok=True)
        partial = target.with_name(f".{target.name}.hermes-pull")
        partial.write_bytes(data)
        os.replace(partial, target)
        self._pushed[remote] = digest
        return 1

    def _remove(self, gone: list[str]) -> None:
        targets = " ".join(_shell(posixpath.join(self.base, remote)) for remote in gone)
        self._check(self.backend.run(f"rm -f -- {targets}", cwd="/", timeout=60, stop=lambda: False), "removal")

    @staticmethod
    def _check(done: Finished, what: str) -> None:
        if done.returncode != 0:
            text = done.output.decode("utf-8", "replace").strip()[-300:]
            raise BackendError(f"the {what} ended with exit code {done.returncode}: {text}")


def attach(backend: Backend, home: Path, more: Callable[[], list[Entry]] = list, *, cap: int = PULL_CAP) -> None:
    """Keep *backend* supplied with *home*'s files (and *more*: the credential files) when it runs on another machine
    (`REMOTE`); the first copy is made now. *cap*: the largest archive brought back when it closes."""
    if backend.name in REMOTE and isinstance(backend, FileJobs):
        staging = Staging(home, backend, more, cap=cap)
        staging.sync(force=True)
        backend.staging = staging
