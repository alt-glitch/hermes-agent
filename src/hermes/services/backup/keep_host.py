"""`hermes import --keep-host`: replace an agent with a backup, keeping what its host set up.

A hosted agent (Hermes Cloud) is provisioned by its platform: its Nous Portal sign-in, its model and
tool routing, its dashboard sign-in and its scheduler limits. The backup brings everything that
makes the agent the user's; the host's part stays as the host set it:

- the root `config.yaml`: the sections in `HOST_CONFIG_KEYS` keep this home's value (or stay
  absent), every other key is the archive's, edited into the archive's own text (comments kept);
- the root `.env`: names `host_env` matches keep this home's lines;
- every `auth.json`: this home's Nous rows (`providers.nous`, the `nous` pool, `active_provider`
  when either side used Nous), merged under the store's lock;
- never taken from the archive: `shared/nous_auth.json`, `install_id`, `webapp/`, lock files;
- replace, not merge: in the root and in each profile the archive carries, a file the archive
  lacks goes (not the root's `workspace/`, `home/` and foreign dot-entries, databases, logs, the
  host's runtime records);
- `--messaging-off`: every messaging bot the archive would run arrives switched off
  (`platforms.<id>.enabled: false`, token kept); `--routines-paused`: every job arrives paused.

First a full backup of this agent is written (the undo point, `backups/pre-transfer-*.zip`, three
kept); an import that did not finish leaves a marker naming it, and a retry reuses it.
"""

from __future__ import annotations

import copy
import json
import secrets
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from hermes.core import fs, scalars
from hermes.core.config import yaml
from hermes.services.backup import archive as _archive, routines, exclusions
from hermes.services.backup.restore import Fate, Member

HOST_CONFIG_KEYS = (
    "model",
    "providers",
    "fallback_providers",
    "fallback",
    "auxiliary",
    "nous",
    "auth",
    "web",
    "image_gen",
    "video_gen",
    "tts",
    "stt",
    "dashboard",
    "webapp",
    "cron",
    "max_concurrent_sessions",
    "max_live_sessions",
)
_HOST_ENV_PREFIXES = ("NOUS_", "HERMES_", "TOOL_GATEWAY_")
_RUNTIME = frozenset(
    {
        "logs",
        "state",
        "runtime",
        ".local",
        "spawn-ledger.json",
        "channel_directory.json",
        "gateway-starts.log",
        "plugin-update-checks",
    }
)
_RUNTIME_FILES = frozenset({("cron", "ticker_last_success"), ("cron", "ticker_heartbeat")})
_AGENT_DOTFILES = frozenset({".env", ".op.env", ".anthropic_oauth.json", ".hermes_history"})
_NOT_BOTS = frozenset({"api_server", "webhook", "msgraph_webhook", "local", "loopback"})
UNDO_PREFIX = "pre-transfer-"
UNDO_KEEP = 3
MARKER = ".transfer-unfinished"
PROFILES_MANIFEST = ".keep-host-profiles.json"
NOUS = "nous"


class Refused(Exception):
    """The keep-host import stopped before it wrote anything."""


def host_env(name: str) -> bool:
    return name == "API_SERVER_KEY" or name.startswith(_HOST_ENV_PREFIXES)


def _env_name(line: str) -> str:
    body = line.strip()
    if not body or body.startswith("#") or "=" not in body:
        return ""
    return body.removeprefix("export ").split("=", 1)[0].strip()


def merge_env(archive: str, host: str) -> str:
    """The archive's `.env` with each host-owned name on this home's line (in place), dropped when this
    home lacks it, and this home's other host-owned lines appended; unchanged when both agree."""

    def host_lines(text: str) -> list[str]:
        return [line for line in text.splitlines() if host_env(_env_name(line))]

    if host_lines(archive) == host_lines(host):
        return archive
    ours = {_env_name(line): line for line in host_lines(host)}
    out = []
    for line in archive.splitlines():
        name = _env_name(line)
        if not host_env(name):
            out.append(line)
        elif name in ours:
            out.append(ours.pop(name))
    return "\n".join([*out, *ours.values()]) + "\n"


def merge_auth(archive: dict[str, Any], host: dict[str, Any]) -> dict[str, Any]:
    """The archive's auth store with this home's Nous sign-in in place of its own."""
    merged = copy.deepcopy(archive)
    for section in ("providers", "credential_pool"):
        raw = host.get(section)
        ours: dict[str, Any] = raw if isinstance(raw, dict) else {}
        theirs = merged.get(section)
        if not isinstance(theirs, dict):
            if NOUS not in ours:
                continue
            theirs = merged[section] = {}
        theirs.pop(NOUS, None)
        if NOUS in ours:
            theirs[NOUS] = copy.deepcopy(ours[NOUS])
    if NOUS in (merged.get("active_provider"), host.get("active_provider")):
        merged["active_provider"] = host.get("active_provider")
    return merged


def _bots() -> list[tuple[str, str, tuple[str, ...]]]:
    from hermes.gateway.platforms import SPECS

    return [(s.name, s.label, s.env) for s in SPECS if s.name not in _NOT_BOTS]


def _env_on(text: str) -> set[str]:
    on = set()
    for line in text.splitlines():
        name = _env_name(line)
        value = line.split("=", 1)[1].strip().strip("'\"") if name else ""
        if value and (not name.endswith("_ENABLED") or scalars.parse_bool(value)):
            on.add(name)
    return on


def bots_off(doc: yaml.Document, env_text: str) -> list[str]:
    """Switch off in *doc* every bot it would run; the names switched off. A bot runs when a block
    the gateway reads sets `enabled` true, or none sets it and `.env` holds its token. Off is
    `platforms.<id>.enabled: false` and no `enabled` in the other blocks (a later block wins)."""
    env, off = _env_on(env_text), []
    for pid, label, names in _bots():
        holders = [("platforms", pid), (pid,), ("gateway", pid), ("gateway", "platforms", pid)]
        blocks = [path for path in holders if isinstance(doc.get(path), dict)]
        flags = [doc.get((*path, "enabled")) for path in blocks if "enabled" in doc.get(path)]
        if not (any(scalars.parse_bool(f) for f in flags) or (not flags and env & set(names))):
            continue
        for path in blocks:
            if path != ("platforms", pid):
                doc.delete((*path, "enabled"))
        doc.set(("platforms", pid, "enabled"), False)
        off.append(label)
    return off


def _put(doc: yaml.Document, path: tuple[str, ...], value: Any) -> None:
    """`doc.set`, adding a mapping's new keys before dropping its old ones, so a block keeps its style."""
    current = doc.get(path)
    if isinstance(current, dict) and isinstance(value, dict) and value:
        for key, child in value.items():
            _put(doc, (*path, str(key)), child)
        for key in [k for k in current if k not in value]:
            doc.delete((*path, str(key)))
    else:
        doc.set(path, value)


def _live(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return b""


def _auth(raw: bytes) -> dict[str, Any]:
    value = json.loads(raw.decode("utf-8-sig") or "{}")
    if not isinstance(value, dict):
        raise ValueError("auth.json is not an auth store")
    return value


def _is_auth(parts: tuple[str, ...]) -> bool:
    return parts == ("auth.json",) or (len(parts) == 3 and parts[0] == "profiles" and parts[2] == "auth.json")


@dataclass
class KeepHost:
    """The policy one keep-host import applies, from `begin` (before the first write) to `finish`."""

    home: Path
    members: list[Member]
    messaging_off: bool = False
    routines_paused: bool = False
    rels: set[str] = field(default_factory=set)
    profiles: set[str] = field(default_factory=set)
    switched: dict[str, list[str]] = field(default_factory=dict)
    paused: dict[str, list[str]] = field(default_factory=dict)
    undo: Path | None = None
    had: set[str] | None = None  # restoring an undo point: the profiles the agent had then
    created: set[str] = field(default_factory=set)

    def __post_init__(self) -> None:
        for m in self.members:
            if m.external or m.fate is Fate.BLOCKED:
                continue
            self.rels.add("/".join(m.parts))
            if (
                len(m.parts) >= 3
                and m.parts[0] == "profiles"
                and not m.parts[1].startswith(".")
                and not self.skips(m.parts)
            ):
                self.profiles.add(m.parts[1])
        if self.had is not None:  # a profile the agent did not have then came with the transfer
            self.created = _profile_names(self.home) - self.had - self.profiles

    def skips(self, parts: tuple[str, ...]) -> bool:
        """Members this home keeps its own copy of."""
        inner = exclusions.home_relative(parts)
        return (
            parts[-2:] == ("shared", "nous_auth.json")
            or parts in (("install_id",), (PROFILES_MANIFEST,))
            or (len(parts) > 1 and parts[0] == "webapp")
            or (parts[-1].endswith(".lock") and inner[0] not in ("skills", "plugins"))
        )

    def linked_folder(self) -> str | None:
        folders = {Path(rel).parent for rel in self.rels}
        for folder in sorted({Path(*f.parts[:n]) for f in folders for n in range(1, len(f.parts) + 1)}):
            if (self.home / folder).is_symlink():
                return folder.as_posix()
        return None

    def summary(self) -> list[str]:
        try:
            cfg = yaml.parse(_live(self.home / "config.yaml").decode("utf-8-sig"))
            store = _auth(_live(self.home / "auth.json"))
        except (OSError, ValueError) as error:
            return [f"  (this agent's settings could not be read: {error})"]
        env = _live(self.home / ".env").decode("utf-8", "replace")
        names = sorted({n for n in map(_env_name, env.splitlines()) if n and host_env(n)})
        signed_in = NOUS in (store.get("providers") or {})
        return [
            f"  config.yaml: {', '.join(k for k in HOST_CONFIG_KEYS if k in cfg) or '(none set here)'}",
            f"  .env: {', '.join(names) or '(none set here)'}",
            f"  auth.json: {'its Nous Portal sign-in' if signed_in else '(not signed in to Nous Portal)'}",
        ]

    # --- the undo point -------------------------------------------------------------------------

    def begin(self, source: Path) -> None:
        """Write the undo point (or reuse an unfinished import's) and mark the import unfinished."""
        backups = self.home / "backups"
        marker = backups / MARKER
        reused = None
        try:
            named = Path(marker.read_text(encoding="utf-8-sig").strip())
            if named.name.startswith(UNDO_PREFIX) and named.is_file() and named.resolve() != source.resolve():
                reused = named
        except OSError:
            pass
        try:
            self.undo = reused or self._undo_point(backups)
            fs.atomic_write(marker, str(self.undo), mode=0o600)
        except OSError as error:
            raise Refused(
                f"could not back up this agent first (the undo point): {error}; nothing was restored"
            ) from error
        if reused:
            print("  An earlier transfer into this agent did not finish; its undo point still applies.")
        print(f"Undo point: {self.undo}\n  To put this agent back: hermes import {self.undo} --force --keep-host")

    def _undo_point(self, backups: Path) -> Path:
        backups.mkdir(parents=True, exist_ok=True, mode=0o700)
        out = backups / f"{UNDO_PREFIX}{datetime.now():%Y-%m-%d-%H%M%S}-{secrets.token_hex(3)}.zip"
        entries, _excluded = _archive.walk(self.home, out)
        manifest = backups / PROFILES_MANIFEST
        fs.atomic_write(manifest, json.dumps(sorted(_profile_names(self.home))), mode=0o600)
        report = _archive.write(self.home, out, [*entries, _archive.Entry(manifest, PROFILES_MANIFEST)])
        if not report.complete:
            out.unlink(missing_ok=True)
            raise OSError("; ".join(report.errors[:3]))
        return out

    # --- per member -----------------------------------------------------------------------------

    def lock(self, member: Member) -> AbstractContextManager[object]:
        """The lock this home's own writers take on the file the member replaces."""
        if member.parts == (".env",):
            return fs.FileLock.beside(self.home / ".env")
        if _is_auth(member.parts):
            return fs.FileLock((self.home.joinpath(*member.parts)).resolve().with_suffix(".lock"))
        return nullcontext()

    def transform(self, member: Member, staged: Path, zf_env: str) -> None:
        """Rewrite the staged copy of a host-owned member as this home keeps it (under `lock`)."""
        parts, target = member.parts, self.home.joinpath(*member.parts)
        inner = exclusions.home_relative(parts)
        if parts == ("config.yaml",) or (self.messaging_off and inner == ("config.yaml",)):
            doc = yaml.Document(staged.read_bytes().decode("utf-8-sig"))
            if parts == ("config.yaml",):
                live = yaml.parse(_live(target).decode("utf-8-sig"))
                for key in HOST_CONFIG_KEYS:
                    if key in live:
                        _put(doc, (key,), live[key])
                    else:
                        doc.delete((key,))
            self._bots_off(doc, parts, zf_env)
            staged.write_text(doc.text, encoding="utf-8")
        elif self.routines_paused and inner == ("cron", "jobs.json"):
            raw, names = routines.pause_all(staged.read_bytes(), datetime.now().astimezone())
            staged.write_bytes(raw)
            if names:
                self.paused["root" if parts[0] != "profiles" else f"profile {parts[1]}"] = names
        elif parts == (".env",):
            archive = staged.read_bytes().decode("utf-8-sig")
            merged = merge_env(archive, _live(target).decode("utf-8", "replace"))
            if merged != archive:
                staged.write_text(merged, encoding="utf-8")
        elif _is_auth(parts):
            archive = _auth(staged.read_bytes())
            live = target.resolve() if target.is_symlink() else target
            merged = merge_auth(archive, _auth(_live(live)))
            if merged != archive:
                staged.write_text(json.dumps(merged, indent=2) + "\n", encoding="utf-8")

    @staticmethod
    def archive_env(names: set[str], read: Callable[[str], bytes], member: Member) -> str:
        """The `.env` beside a config member in the archive ("" when it carries none)."""
        if not member.parts or member.parts[-1] != "config.yaml":
            return ""
        env_name = member.name[: -len("config.yaml")] + ".env"
        return read(env_name).decode("utf-8-sig", "replace") if env_name in names else ""

    def _bots_off(self, doc: yaml.Document, parts: tuple[str, ...], env_text: str) -> None:
        if self.messaging_off and (off := bots_off(doc, env_text)):
            self.switched["root" if parts[0] != "profiles" else f"profile {parts[1]}"] = off

    # --- after the last write -------------------------------------------------------------------

    def finish(self, errors: list[str]) -> list[str]:
        """After a restore with no errors: clear what the archive lacks; report; problems found."""
        problems = [] if errors else self._clear_absent_host_files()
        if not errors and not problems:
            try:
                if removed := self._prune():
                    print(f"  Removed {removed} file(s) the backup does not have.")
            except OSError as error:
                problems.append(f"  removing files the backup does not have: {error}")
        if not errors and not problems and self.messaging_off:
            problems = self._profiles_without_config()
        self._report()
        left = sorted(
            p.name
            for p in (self.home / "profiles").glob("*")
            if p.is_dir() and not p.name.startswith(".") and p.name not in self.profiles | self.created
        )
        if left:
            print(f"  Left as they are (not in this backup): profile(s) {', '.join(left)}")
        if errors or problems:
            print(
                f"\n  The restore did not finish. To put this agent back: hermes import {self.undo} --force --keep-host"
            )
            return problems
        problems = self._remove_created()
        if problems:
            return problems
        (self.home / "backups" / MARKER).unlink(missing_ok=True)
        _prune_undo(self.home / "backups")
        return []

    def _remove_created(self) -> list[str]:
        from hermes.core.home import ProfileId, ProfileStore

        problems = []
        for name in sorted(self.created):
            try:
                ProfileStore(self.home).delete(ProfileId.parse(name))
                print(f"  Removed profile {name} (the transfer brought it).")
            except (OSError, ValueError) as error:
                problems.append(f"  profiles/{name}: {error}")
        return problems

    def _report(self) -> None:
        names = list(dict.fromkeys(n for off in self.switched.values() for n in off))
        if names:
            print(f"Messaging switched off: {', '.join(names)}")
            for where, off in sorted(self.switched.items()):
                print(f"  {where}: {', '.join(off)} (token and settings kept; turn on on the Messaging page)")
        if count := sum(len(n) for n in self.paused.values()):
            print(f"Routines paused: {count}")
            for where, names in sorted(self.paused.items()):
                print(f"  {where}: {', '.join(names)} (resume on the Routines page)")

    def _clear_absent_host_files(self) -> list[str]:
        """A host file the archive does not carry keeps only its host-owned part."""
        problems = []
        steps = [
            ("auth.json",),
            *(("profiles", n, "auth.json") for n in sorted(self.profiles)),
            ("config.yaml",),
            (".env",),
        ]
        for parts in steps:
            rel, target = "/".join(parts), self.home.joinpath(*parts)
            if rel in self.rels or not _live(target):
                continue
            try:
                if parts == ("config.yaml",):
                    doc = yaml.Document(_live(target).decode("utf-8-sig"))
                    for key in [k for k in doc.data if k not in HOST_CONFIG_KEYS]:
                        doc.delete((key,))
                    self._bots_off(doc, parts, self._root_env())
                    fs.atomic_write(target, doc.text.encode("utf-8"))
                elif parts == (".env",):
                    with fs.FileLock.beside(target):
                        fs.atomic_write(target, merge_env("", _live(target).decode("utf-8")).encode(), mode=0o600)
                else:
                    with fs.FileLock(target.resolve().with_suffix(".lock")):
                        fs.write_secret(
                            target, (json.dumps(merge_auth({}, _auth(_live(target))), indent=2) + "\n").encode()
                        )
            except (OSError, ValueError) as error:
                problems.append(f"  {rel}: {error}")
        return problems

    def _root_env(self) -> str:
        live = _live(self.home / ".env").decode("utf-8", "replace")
        return live if ".env" in self.rels else merge_env("", live)

    def _replaceable(self, parts: tuple[str, ...]) -> bool:
        if parts[0] == "profiles" and (len(parts) < 3 or parts[1] not in self.profiles):
            return False
        if parts[0] in ("workspace", "home") or (parts[0].startswith(".") and parts[0] not in _AGENT_DOTFILES):
            return False
        inner = exclusions.home_relative(parts)
        return not (
            parts in (("config.yaml",), (".env",), ("auth.json",))
            or _is_auth(parts)
            or self.skips(parts)
            or inner[0] in _RUNTIME
            or inner in _RUNTIME_FILES
            or parts[-1].endswith((".db", *exclusions.SIDECARS))
            or exclusions.import_skip(parts) is not None
        )

    def _prune(self) -> int:
        """Remove what the archive does not carry. The walk is the backup's: it never enters a linked
        folder and yields regular files only, so nothing behind a link is touched."""
        entries, _excluded = _archive.walk(self.home, self.home / "backups" / "none.zip")
        stale = [
            e.path for e in entries if e.arcname not in self.rels and self._replaceable(tuple(e.arcname.split("/")))
        ]
        for path in stale:
            path.unlink()
        keep = {self.home, self.home / "profiles", *(self.home / "profiles" / n for n in self.profiles)}
        for folder in sorted({p.parent for p in stale}, key=lambda p: len(p.parts), reverse=True):
            while folder not in keep and folder.is_dir() and not any(folder.iterdir()):
                folder.rmdir()
                folder = folder.parent
        return len(stale)

    def _profiles_without_config(self) -> list[str]:
        """A profile the archive brings without a config.yaml runs the bots its .env has tokens for."""
        problems = []
        for name in sorted(self.profiles):
            if f"profiles/{name}/config.yaml" in self.rels:
                continue
            home = self.home / "profiles" / name
            doc = yaml.Document("")
            self._bots_off(doc, ("profiles", name, "config.yaml"), _live(home / ".env").decode("utf-8", "replace"))
            if doc.data:
                try:
                    fs.atomic_write(home / "config.yaml", doc.text.encode("utf-8"), mode=0o600)
                except OSError as error:
                    problems.append(f"  profiles/{name}/config.yaml: {error}")
        return problems


def _profile_names(home: Path) -> set[str]:
    from hermes.core.home import ProfileStore

    try:
        return {p.name for p in ProfileStore(home).profiles()}
    except OSError:
        return set()


def _prune_undo(backups: Path) -> None:
    try:
        points = sorted(
            (p for p in backups.iterdir() if p.name.startswith(UNDO_PREFIX) and p.suffix == ".zip"),
            key=lambda p: p.name,
            reverse=True,
        )
    except OSError:
        return
    for path in points[UNDO_KEEP:]:
        path.unlink(missing_ok=True)


def had_profiles(members: list[Member], staged: dict[str, Path]) -> set[str] | None:
    """The profile list an undo point carries; None for any other archive."""
    member = next((m for m in members if m.parts == (PROFILES_MANIFEST,) and m.name in staged), None)
    if member is None:
        return None
    try:
        names = json.loads(staged[member.name].read_text(encoding="utf-8-sig"))
    except ValueError as error:
        raise Refused(f"the undo point's profile list is unreadable ({error}); nothing was restored") from error
    return {str(n) for n in names} if isinstance(names, list) else None
