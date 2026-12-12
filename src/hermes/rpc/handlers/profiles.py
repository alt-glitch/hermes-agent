"""One profile directory per agent. Every create, clone, import and rename uses ProfileStore.

The editor and archive verbs operate on the selected profile without starting its agent.
"""

import json
import os
import re
import sqlite3
import tarfile
import time
from collections.abc import Generator
from contextlib import closing, contextmanager, suppress
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.core import fs, liveness
from hermes.core.config import yaml
from hermes.core.config.store import ConfigStore, Unreadable, copy_tree
from hermes.core.home import (
    RESERVED_NAMES,
    Home,
    InvalidProfileName,
    ProfileExists,
    ProfileId,
    ProfileMissing,
    ProfileState,
    ProfileStore,
)
from hermes.core.profiles import archive, clone, names
from hermes.rpc import methods as m
from hermes.rpc.handlers import avatars, config_files
from hermes.rpc.handlers.gateway_state import read as read_gateway
from hermes.rpc.server import Call, Fail, Handlers
from hermes.rpc.transport import codec
from hermes.rpc.types import AgentSection, Profile
from hermes.store import StoreError, open_existing_state, purge_profile, rekey_profile
from hermes.store.db import Database
from hermes.store.sessions import inspect_history
from hermes.tools.knowledge import profiles as descriptions

if TYPE_CHECKING:
    from hermes.rpc.assembly import Services

_PROFILE_DIRS = ("memories", "sessions", "skills", "skins", "logs", "plans", "workspace", "cron", "home")
_PLACEHOLDER_ENV = ("# Per-profile secrets for this Hermes profile.\n"
                    "# API keys and tokens set here override the shell environment.\n"
                    "# Behavioral settings belong in config.yaml, not here.\n")


def register(handlers: Handlers[Services]) -> None:
    handlers.add(m.PROFILES_LIST)(profiles_list)
    handlers.add(m.PROFILES_CREATE)(profiles_create)
    handlers.add(m.PROFILES_DELETE)(profiles_delete)
    handlers.add(m.PROFILES_RENAME)(profiles_rename)
    handlers.add(m.PROFILES_ACTIVATE)(profiles_activate)
    handlers.add(m.PROFILES_GET_SOUL)(get_soul)
    handlers.add(m.PROFILES_SET_SOUL)(set_soul)
    handlers.add(m.PROFILES_UPDATE)(update)
    handlers.add(m.PROFILES_AVATAR)(get_avatar)
    handlers.add(m.PROFILES_DESCRIBE)(describe)
    handlers.add(m.PROFILES_IMPORT)(import_profile)
    handlers.add(m.PROFILES_EXPORT)(export_profile)


def profiles_list(call: Call[Services], params: m.Empty) -> m.Profiles:
    home = call.services.home
    store = home.store
    try:
        named = store.profiles()
    except PermissionError:
        raise Fail("unsupported", f"{store.profiles_dir} cannot be listed by this process") from None
    active = _active(store)
    return m.Profiles(profiles=tuple(_profile(store, profile, active) for profile in [ProfileId.DEFAULT, *named]),
                      serving=home.profile.name)


def profiles_create(call: Call[Services], params: m.CreateProfile) -> Profile:
    profile = _profile_id(params.name, "$.name")
    if profile.name in RESERVED_NAMES:
        raise Fail("invalid_params", f"{profile.name!r} is reserved; choose another name", path="$.name")
    home = call.services.home
    prepared = _prepare_clone(home, params.clone_from) if params.clone_from is not None else None
    seed = clone.seed_sections(config_files.read(home).user) if prepared is None else {}

    def build(staging: Path) -> None:
        if prepared is not None:
            clone.build(staging, prepared)
        else:
            for name in _PROFILE_DIRS:
                (staging / name).mkdir()
            fs.write_secret(staging / ".env", _PLACEHOLDER_ENV)
            if seed:
                ConfigStore(staging).update(lambda doc: doc.replace(copy_tree(seed)))
        # Finish the identity before publication, including any override of a cloned SOUL.
        if params.soul is not None:
            soul = staging / "SOUL.md"
            soul.unlink(missing_ok=True)
            fs.atomic_write(soul, params.soul)
        _edit_meta(staging, m.UpdateProfile(name=profile.name, description=params.description or None,
                                            display_name=params.display_name or None))

    try:
        home.store.create(profile, build)
    except ProfileExists as error:
        raise Fail("conflict", str(error), path="$.name") from None
    return _profile(home.store, profile, _active(home.store))


def _prepare_clone(home: Home, raw_source: str) -> clone.Prepared:
    """A clone leaves the source's bot tokens, allowlists and platform sections behind."""
    from hermes.agent.prompt import DEFAULT_IDENTITY, SEEDED_SOULS

    source = live_profile(home.store, raw_source, "$.clone_from")
    request = clone.CloneRequest(source=source, launch=home, soul=DEFAULT_IDENTITY, seeded_souls=SEEDED_SOULS)
    try:
        return clone.prepare(request)
    except clone.CloneRefused as refused:
        if refused.reason is clone.Refusal.SOURCE_MISSING:
            raise Fail("not_found", f"no profile named {raw_source!r}", path="$.clone_from") from None
        raise Fail("unsupported", f"Cannot clone {raw_source!r}: {refused.reason.value}", path="$.clone_from") from None


def live_profile(store: ProfileStore, name: str, path: str = "$.name") -> Home:
    profile = _profile_id(name, path)
    if store.state(profile) is not ProfileState.LIVE:
        raise Fail("not_found", f"no profile named {name!r}", path=path)
    return store.home(profile)


def roster_home(call: Call[Services], profile: str | None) -> Home:
    home = call.services.home
    return home if profile is None or profile == home.profile.name else live_profile(home.store, profile, "$.profile")


@contextmanager
def roster_history(call: Call[Services], home: Home) -> Generator[Database | None]:
    """Only use the serving profile's live handle for its own history."""
    if home.profile == call.services.home.profile:
        yield call.services.state
    else:
        with inspect_history(home.path) as reader:
            yield reader.db if reader else None


def profiles_delete(call: Call[Services], params: m.ProfileRef) -> m.Deleted:
    home = call.services.home
    profile = _other_profile(home, params.name, "deleted")
    if home.store.state(profile) not in (ProfileState.LIVE, ProfileState.SHELL, ProfileState.DELETE_INCOMPLETE):
        return m.Deleted(deleted=False)
    try:
        with _release_profile(call, home.store.home(profile)), _route_store(call) as routes:
            if routes is None:
                home.store.delete(profile)
            else:
                purge_profile(routes, profile.name, before_commit=lambda: home.store.delete(profile))
    except ProfileMissing:
        return m.Deleted(deleted=False)
    return m.Deleted(deleted=True)


def profiles_rename(call: Call[Services], params: m.RenameProfile) -> Profile:
    home = call.services.home
    old = _other_profile(home, params.name, "renamed")
    new = _profile_id(params.to, "$.to")
    if new.is_default or new.name in RESERVED_NAMES:
        raise Fail("invalid_params", f"{new.name!r} is reserved; choose another name", path="$.to")
    if os.path.lexists(home.store.home(new).path):
        raise Fail("conflict", f"A profile named '{new}' already exists.", path="$.to")
    try:
        target = home.store.home(new)
        with _release_profile(call, home.store.home(old)), liveness.change_lock(target), _route_store(call) as routes:
            _move_identity(home.store, old, target, routes)
    except ProfileMissing:
        raise Fail("not_found", f"no profile named {old.name!r}", path="$.name") from None
    except ProfileExists as error:
        raise Fail("conflict", str(error), path="$.to") from None
    return _profile(home.store, new, _active(home.store))


@contextmanager
def _route_store(call: Call[Services]) -> Generator[Database | None]:
    """The shared routing index always belongs to the root, even on a named connection."""
    home = call.services.home
    try:
        if home.profile.is_default:
            yield call.services.state
            return
        routes = open_existing_state(home.root)
        if routes is None:
            yield None
        else:
            with closing(routes):
                yield routes
    except (StoreError, sqlite3.Error) as error:
        raise Fail("conflict", f"Could not update the profile's conversation history: {error}") from None


def _move_identity(store: ProfileStore, old: ProfileId, target: Home, routes: Database | None) -> None:
    """Both names are withdrawn until the root's routes and the moved history agree.
    Close SQLite before moving a directory, including when putting it back on Windows."""
    new = target.profile
    previous = store.tomb(new)
    source = store.home(old).path
    state_file = source / "state.db"
    if source.is_symlink() or state_file.is_symlink() or (state_file.exists() and state_file.stat().st_nlink > 1):
        raise Fail("conflict", "This profile uses a linked history or home. Move it to its own directory first.")
    original = source.stat()

    def publish() -> None:
        try:
            store.rename(old, new)
            history = open_existing_state(target.path)
            if history is not None:
                with closing(history):
                    rekey_profile(history, old.name, new.name, home=target.path)
        except BaseException:
            if not source.exists() and target.path.is_dir() and os.path.samestat(original, target.path.stat()):
                store.rename(new, old)
                store.mark(new, previous)
            raise

    if routes is None:
        publish()
    else:
        rekey_profile(routes, old.name, new.name, before_commit=publish)
    # The rename is complete. Preserve the same advisory names as the CLI for group chat members.
    with suppress(OSError, ValueError):
        path = target.path / "profile.yaml"
        with fs.FileLock.beside(path):
            doc = _metadata(target.path)
            names = doc.get(("previous_names",))
            history = list(names) if isinstance(names, list) else []
            if old.name not in history:
                doc.set(("previous_names",), [*history, old.name])
                fs.atomic_write(path, doc.text)


def profiles_activate(call: Call[Services], params: m.ProfileRef) -> Profile:
    store = call.services.home.store
    profile = _profile_id(params.name, "$.name")
    if store.state(profile) is not ProfileState.LIVE:
        raise Fail("not_found", f"no profile named {profile.name!r}", path="$.name")
    store.write_sticky(profile)
    return _profile(store, profile, profile.name)


def _profile_id(raw: str, path: str) -> ProfileId:
    try:
        return ProfileId.parse(raw)
    except InvalidProfileName as error:
        raise Fail("invalid_params", str(error), path=path) from None


def _other_profile(home: Home, raw: str, verb: str) -> ProfileId:
    profile = _profile_id(raw, "$.name")
    if profile.is_default:
        raise Fail("invalid_params", f"the default profile cannot be {verb}", path="$.name")
    if profile == home.profile:
        raise Fail("conflict", f"this server serves {profile.name!r}; it cannot be {verb} while it runs",
                   path="$.name")
    return profile


@contextmanager
def _release_profile(call: Call[Services], home: Home, *, timeout: float = 12) -> Generator[None]:
    """Wait for the host to close its secondary runtime before touching the directory.

    A standalone gateway must be stopped explicitly. Wait before ProfileStore records a
    delete so that cancellation, timeout or a crash during the wait leaves no tombstone.
    """
    name = home.profile.name
    if not home.path.is_dir():
        raise ProfileMissing(home.profile, home.path, f"No profile named '{name}'.", from_sticky=False)
    identity = home.path.lstat()
    try:
        with liveness.change_lock(home):
            # A gateway may already have checked the name but not yet published its lease.
            with fs.FileLock.beside(home.path / "gateway.lock", timeout=2):
                root = liveness.gateway(home.root)
            deadline = time.monotonic() + timeout
            while True:
                if call.connection.closed:
                    raise Fail("conflict", "The client disconnected before changing the profile.")
                current = liveness.gateway(home.path)
                if current is None and read_gateway(home.path).pid is None:
                    break
                if not (current and current.owner and root and current.owner == root.owner):
                    raise Fail("busy", f"the gateway of {name!r} is running; stop it first "
                               f"(`hermes -p {name} gateway stop`)")
                if time.monotonic() >= deadline:
                    raise Fail("busy", "The gateway is still releasing this profile. Try again.")
                time.sleep(0.05)
            if not os.path.samestat(identity, home.path.lstat()):
                raise Fail("conflict", "The profile was moved or replaced.")
            yield
    except fs.LockTimeout:
        raise Fail("busy", "The profile is being changed. Try again.") from None


def _active(store: ProfileStore) -> str:
    sticky = store.read_sticky()
    try:
        profile = ProfileId.parse(sticky) if sticky else ProfileId.DEFAULT
    except InvalidProfileName:
        return "default"
    return profile.name if store.state(profile) is ProfileState.LIVE else "default"


def _profile(store: ProfileStore, profile: ProfileId, active: str) -> Profile:
    path = store.home(profile).path
    try:
        model: object = ConfigStore(path).user().get("model")
    except Unreadable:
        model = None
    name = model.get("default") if isinstance(model, dict) else model
    try:
        doc = _metadata(path)
    except (OSError, ValueError):  # An unreadable profile.yaml cannot break the roster.
        doc = yaml.Document()

    def label(key: str) -> str | None:
        value = doc.get((key,))
        return (str(value).strip() or None) if isinstance(value, str | int | float) else None

    sid, title = doc.get((*_BOT, "sectionId")), doc.get((*_BOT, "sectionName"))
    section = None
    if isinstance(sid, str) and sid.strip():
        section = AgentSection(id=sid.strip(), name=title.strip() if isinstance(title, str) else "")
    groups = doc.get((*_BOT, "groups"))
    if not isinstance(groups, list):
        groups = [doc.get((*_BOT, "group"))]
    revision = doc.get(_REVISION)
    color, shape = doc.get((*_BOT, "color")), doc.get((*_BOT, "shape"))
    return Profile(name=profile.name, path=os.fspath(path), active=active == profile.name,
                   model=str(name) if isinstance(name, str) and name.strip() else None,
                   display_name=label("display_name"), description=label("description"),
                   color=color if isinstance(color, str) else None, shape=shape if isinstance(shape, str) else None,
                   avatar_revision=avatars.revision(path),
                   screen_auto_open=doc.get((*_BOT, "screenAutoOpen")) is True,
                   section=section, groups=_groups(groups), pinned=doc.get((*_BOT, "pinned")) is True,
                   revision=revision if _valid_revision(revision) else 0)


_BOT = ("ui_meta", "hermes-bots")
_REVISION = ("_ui_meta_revisions", "hermes-bots")


def _metadata(folder: Path) -> yaml.Document:
    try:
        return yaml.Document((folder / "profile.yaml").read_bytes().decode("utf-8"))
    except FileNotFoundError:
        return yaml.Document()


def roster_hidden(folder: Path) -> bool:
    """An agent hidden from the roster does not send notification previews."""
    try:
        return _metadata(folder).get((*_BOT, "hidden")) is True
    except (OSError, ValueError):
        return True


def _groups(names: list[object] | tuple[str, ...]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(name.strip() for name in names if isinstance(name, str) and name.strip()))


def _valid_revision(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 0 <= value < 2**53


def _edit_agent(doc: yaml.Document, change: m.UpdateProfile) -> None:
    """Compare the plugin revision before touching any field, even on removal.
    Other clients use the revision to reject stale copies of this entire namespace."""
    if change.revision is None:
        raise Fail("invalid_params", "Pass the agent revision from profiles.list.", path="$.revision")
    for key in [("ui_meta",), _BOT, ("_ui_meta_revisions",)]:
        existing = doc.get(key)
        if existing is not yaml.MISSING and not isinstance(existing, dict):
            raise Fail("conflict", "The existing profile metadata is not a mapping.")
    revision = doc.get(_REVISION)
    if revision is yaml.MISSING:
        revision = 0
    if not _valid_revision(revision) or revision != change.revision or not _valid_revision(revision + 1):
        raise Fail("conflict", "The agent changed. Reload it before saving.", path="$.revision")
    if change.section is not None:
        sid, name = change.section.id.strip(), change.section.name.strip()
        if bool(sid) != bool(name):
            raise Fail("invalid_params", "Specify both section id and name or clear both.", path="$.section")
        doc.set((*_BOT, "sectionId"), sid or None)
        doc.set((*_BOT, "sectionName"), name or None)
    if change.screen_auto_open is not None:
        doc.set((*_BOT, "screenAutoOpen"), change.screen_auto_open)
    if change.pinned is not None:
        doc.set((*_BOT, "pinned"), change.pinned)
    if change.color is not None:
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", change.color):
            raise Fail("invalid_params", "Use a six-digit hex color.", path="$.color")
        doc.set((*_BOT, "color"), change.color)
    if change.shape is not None:
        shape = re.fullmatch(r"orb:([0-9]{1,3})(?::inv)?", change.shape)
        if not shape or int(shape[1]) >= 256:
            raise Fail("invalid_params", "Choose one of the 256 artwork cells.", path="$.shape")
        doc.set((*_BOT, "shape"), change.shape)
        doc.set((*_BOT, "imageKind"), "shape")
    if change.avatar is not None:
        doc.set((*_BOT, "imageKind"), "photo" if change.avatar else "shape")
    if change.color is not None or change.shape is not None or change.avatar is not None:
        doc.set((*_BOT, "custom"), True)
    if change.groups is not None:
        groups = _groups(change.groups)
        doc.set((*_BOT, "groups"), list(groups))
        doc.set((*_BOT, "group"), groups[0] if groups else None)
    if len(json.dumps({"hermes-bots": doc.get(_BOT)}, default=str)) > 65536:
        raise Fail("invalid_params", "Agent metadata exceeds 64 KiB.")
    doc.set(_REVISION, revision + 1)


def _edit_meta(folder: Path, change: m.UpdateProfile) -> None:
    """Leave unrelated distribution metadata and handwritten comments in place."""
    agent = any(value is not None for value in
                (change.section, change.groups, change.pinned, change.color, change.shape, change.avatar,
                 change.screen_auto_open))
    if change.description is None and change.display_name is None and not agent:
        return
    path = folder / "profile.yaml"
    doc = _metadata(folder)
    if agent:
        _edit_agent(doc, change)
    if change.display_name is not None:
        doc.set(("display_name",), change.display_name.strip())
    if change.description is not None:
        doc.set(("description",), change.description.strip())
        doc.set(("description_auto",), False)
    if change.avatar is None:
        fs.atomic_write(path, doc.text)
    else:
        with avatars.change(folder, change.avatar, change.avatar_revision):
            fs.atomic_write(path, doc.text)


def get_avatar(call: Call[Services], params: m.ProfileRef) -> m.ProfileAvatar:
    folder = live_profile(call.services.home.store, params.name).path
    return m.ProfileAvatar(data=avatars.read(folder))


def update(call: Call[Services], params: m.UpdateProfile) -> Profile:
    home = live_profile(call.services.home.store, params.name)
    try:
        identity = home.path.stat()
        with fs.FileLock.beside(home.path / "profile.yaml"):
            same = os.path.samestat(identity, home.path.stat())
            if not same or home.store.state(home.profile) is not ProfileState.LIVE:
                raise Fail("conflict", "The profile was moved or replaced.")
            _edit_meta(home.path, params)
            return _profile(home.store, home.profile, _active(home.store))
    except fs.LockTimeout:
        raise Fail("busy", "The profile is being edited. Try again.") from None
    except (ValueError, OSError) as error:
        raise Fail("conflict", f"Could not edit profile.yaml: {error}") from None


def _soul(path: Path) -> m.ProfileSoul:
    try:
        content = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return m.ProfileSoul(exists=False, content="", revision="missing")
    except (OSError, UnicodeError) as error:
        raise Fail("conflict", f"Could not read SOUL.md: {error}") from None
    return m.ProfileSoul(exists=True, content=content, revision=config_files.revision_of(content))


def get_soul(call: Call[Services], params: m.ProfileRef) -> m.ProfileSoul:
    return _soul(live_profile(call.services.home.store, params.name).path / "SOUL.md")


def set_soul(call: Call[Services], params: m.SetProfileSoul) -> m.ProfileSoul:
    path = live_profile(call.services.home.store, params.name).path / "SOUL.md"
    try:
        with fs.FileLock.beside(path):
            if _soul(path).revision != params.revision:
                raise Fail("conflict", "SOUL.md changed since it was opened. Reopen it before saving.")
            fs.atomic_write(path, params.content)
            return _soul(path)
    except fs.LockTimeout:
        raise Fail("busy", "SOUL.md is being edited. Try again.") from None
    except OSError as error:
        raise Fail("conflict", f"Could not save SOUL.md: {error}") from None


def _appearance(home: Home) -> m.ProfileAppearance | None:
    """A CLI export has no overlay. A malformed one never invalidates a successful import."""
    path = home.path / "desktop.json"
    try:
        if path.is_symlink() or not path.is_file():
            return None
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict) or data.get("version", 1) != 1:
            return None
        skin, mode, color = data.get("skin"), data.get("mode"), data.get("profileColor")
        themes = data.get("themes")
        return codec.decode(m.ProfileAppearance, {
            "skin": skin if isinstance(skin, str) else "",
            "mode": mode if mode in ("dark", "light") else "system",
            "profile_color": color if isinstance(color, str) else None,
            "layout_tree": data.get("layoutTree"),
            "themes": themes if isinstance(themes, dict) else {},
        })
    except (OSError, ValueError, RecursionError):
        return None


def export_profile(call: Call[Services], params: m.ExportProfile) -> m.ProfileArchive:
    source = live_profile(call.services.home.store, params.name)
    target = Path(params.destination)
    if not target.is_absolute() or not target.name.lower().endswith((".tar.gz", ".tgz")):
        raise Fail("invalid_params", "Choose a .tar.gz or .tgz archive.", path="$.destination")
    desktop = params.desktop
    overlay = json.dumps({
        "version": 1, "skin": desktop.skin, "mode": desktop.mode, "profileColor": desktop.profile_color,
        "layoutTree": desktop.layout_tree, **({"themes": desktop.themes} if desktop.themes else {}),
    }, ensure_ascii=False, indent=2)
    try:
        archive.export_profile(source.store, source.profile, str(target), desktop=overlay)
    except (OSError, ValueError, tarfile.TarError) as error:
        raise Fail("invalid_params", str(error), path="$.destination") from None
    return m.ProfileArchive(archive=str(target))


def import_profile(call: Call[Services], params: m.ImportProfile) -> m.ImportedProfile:
    home = call.services.home
    source = Path(params.archive)
    if not source.is_absolute() or not source.is_file():
        raise Fail("invalid_params", "Choose a profile archive.", path="$.archive")
    environ = config_files.environ()
    try:
        imported = archive.import_profile(home, source, environ, name=params.name)
    except (FileExistsError, archive.NameRequired) as error:
        raise Fail("conflict", str(error), path="$.name") from None
    except (OSError, ValueError, EOFError, tarfile.TarError) as error:
        raise Fail("invalid_params", str(error), path="$.archive") from None
    name = imported.profile.name
    # Like the CLI, install the optional alias only when it cannot shadow an existing command.
    with suppress(names.WrapperError, OSError):
        if names.alias_collision(name, home, environ) is None and not os.path.lexists(
                names.wrapper_path(environ, name)):
            names.write_wrapper(name, name, environ)
    return m.ImportedProfile(name=name, desktop=_appearance(imported))


def describe(call: Call[Services], params: m.ProfileRef) -> Profile:
    home = call.services.home
    target = live_profile(home.store, params.name)
    try:
        descriptions.describe(home, target, config_files.environ(), overwrite=True)
    except (OSError, Unreadable, ValueError) as error:
        raise Fail("conflict", str(error)) from None
    return _profile(target.store, target.profile, _active(target.store))
