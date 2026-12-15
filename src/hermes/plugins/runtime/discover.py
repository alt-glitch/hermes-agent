"""Finding plugins on disk and reading what they declare, without importing any of them.

A profile's plugins live in `<profile>/plugins/<id>/`; with `HERMES_ENABLE_PROJECT_PLUGINS` truthy, also
in `<cwd>/.hermes/plugins/<id>/` (a project plugin is code from whatever folder Hermes starts in, so it is
opt-in: `main`'s 10d719ac1b). A directory holding `plugin.toml` is a plugin for this API; one holding only
`plugin.yaml`/`plugin.yml`/`plugin.json` was written for `main`'s plugin API and is listed, never loaded.

Plugins bundled with Hermes (`<release>/plugins/bundled/<id>/`, `main`'s `<repo>/plugins/<name>/`) are listed in
every profile and load only when `plugins.enabled` names them; a profile's own plugin of the same id wins.
"""

import enum
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.core.config.store import ConfigStore, Unreadable
from hermes.core.fs import CorruptFile, update_json
from hermes.core.scalars import parse_bool
from hermes.plugins.resources import release_root
from hermes.plugins.scope import left_core_sentence, left_out, plugin_id

if TYPE_CHECKING:
    from hermes_plugin import Manifest

    from hermes.core.home import Home

PLUGINS_DIR = "plugins"
BUNDLED_DIR = "bundled"
PROJECT_ENV = "HERMES_ENABLE_PROJECT_PLUGINS"
STAGING_PREFIXES = (".install-", ".update-", ".remove-")
PREVIOUS_MANIFESTS = ("plugin.yaml", "plugin.yml", "plugin.json")
# Folders other tools leave in a plugin root that are never plugins (`main`'s 30-45 of plugin_identity.py).
_NOT_PLUGINS = frozenset({"node_modules", "__pycache__", "__MACOSX"})


class Origin(enum.StrEnum):
    USER = "user"
    PROJECT = "project"
    PORT = "port"  # a port shipped with Hermes, loaded for the user's previous-API plugin of the same id
    BUNDLED = "bundled"  # shipped with Hermes and listed in every profile, opt-in as in `main`


def ports_root() -> Path:
    """The ports shipped with this Hermes (`<checkout>/plugins`): part of the release the user runs, so their
    code is pinned by it like the rest of Hermes."""
    return release_root() / PLUGINS_DIR


def bundled_root() -> Path:
    return ports_root() / BUNDLED_DIR


def port_of(plugin_id: str) -> Path | None:
    """The shipped port of *plugin_id*, when there is one."""
    if not _candidate(plugin_id) or "/" in plugin_id or "\\" in plugin_id:
        return None
    folder = ports_root() / plugin_id
    return folder if (folder / "plugin.toml").is_file() else None


@dataclass(frozen=True, slots=True)
class Found:
    """One plugin directory as discovery saw it. `manifest` is None when it could not be read; `problems`
    says why (or what else is wrong). `previous_api` marks a plugin written for `main`'s API;
    `left_out` one this version leaves out (installed, or only named in `plugins.enabled`: then `path` does not
    exist)."""

    id: str
    path: Path
    origin: Origin
    manifest: Manifest | None
    problems: tuple[str, ...] = ()
    previous_api: bool = False
    left_out: bool = False


def plugins_root(home: Home) -> Path:
    return home.path / PLUGINS_DIR


def roots(home: Home, environ: Mapping[str, str], cwd: Path | None) -> tuple[tuple[Path, Origin], ...]:
    """Where to look, in order; a later root's plugin with the same id is reported as a clash, never loaded
    over an earlier one."""
    found: list[tuple[Path, Origin]] = [(plugins_root(home), Origin.USER)]
    if cwd is not None and parse_bool(environ.get(PROJECT_ENV, "")):
        found.append((cwd / ".hermes" / PLUGINS_DIR, Origin.PROJECT))
    return tuple(found)


def has_any(home: Home) -> bool:
    """Whether the profile could have a plugin to load: one listdir, else whether `plugins.enabled` names a
    bundled plugin or a port a core-era key became. Lets a process with no plugins skip importing the plugin API."""
    try:
        with os.scandir(plugins_root(home)) as entries:
            if any(_candidate(entry.name) and entry.is_dir() for entry in entries):
                return True
    except OSError:
        pass
    return bool(enabled_bundled(home)) or any(port_of(n) for n in enabled_names(home))


def enabled_names(home: Home, key: str = "enabled") -> tuple[str, ...]:
    """The plugin ids the profile's `plugins.enabled` (or *key*: `disabled`) names, core-era keys read as the plugin
    they became (an unreadable config names none)."""
    try:
        section = ConfigStore(home.path).user().get("plugins")
    except (Unreadable, OSError):
        return ()
    listed = section.get(key) if isinstance(section, dict) else None
    if not isinstance(listed, list):
        return ()
    return tuple(dict.fromkeys(plugin_id(name) for name in listed if isinstance(name, str)))


def enabled_bundled(home: Home) -> tuple[str, ...]:
    """The bundled plugins the profile's `plugins.enabled` names."""
    return tuple(name for name in enabled_names(home) if _candidate(name) and "/" not in name and "\\" not in name
                 and (bundled_root() / name / "plugin.toml").is_file())


UNLOADED_NOTE = "a plugin written for the previous plugin API: not loaded; see `hermes plugins list`"
WHAT_TO_DO = ("this Hermes cannot load plugins written for the previous plugin API and has no port of it yet; "
              "its features are off here (the previous Hermes still loads it from the same folder). Remove it "
              "with `hermes plugins remove {id}` to stop this notice; `hermes plugins doctor {id}` shows its "
              "author what porting it takes.")


def unloaded(home: Home, name: str) -> str | None:
    """Why nothing answers to *name* (a plugin id, or a model provider or toolset a plugin registered) when the
    profile has a plugin written for `main`'s plugin API that this build finds and does not load, else None.
    A plugin of that id costs one stat per manifest name; finding the plugin that registered a provider of
    another name reads those plugins' Python as text (only on this error path, never imported)."""
    if not name or not _candidate(name) or "/" in name or "\\" in name:
        return None
    if _previous(plugins_root(home) / name):
        return None if port_of(name) is not None else left_out(name) or UNLOADED_NOTE
    for other in previous_api(home):
        if _registers(plugins_root(home) / other, name):
            return f"{UNLOADED_NOTE} ({other})"
    return None


def previous_api(home: Home) -> tuple[str, ...]:
    """The profile's plugins written for `main`'s plugin API that this build does not load (no shipped port) and
    does not leave out on purpose."""
    return tuple(n for n in _previous_folders(home) if port_of(n) is None and left_out(n) is None)


def left_out_here(home: Home) -> tuple[str, ...]:
    """The left-out plugins the profile has installed (a previous-API folder) or names in `plugins.enabled`."""
    named = [n for n in (*_previous_folders(home), *enabled_names(home)) if left_out(n) and port_of(n) is None]
    return tuple(dict.fromkeys(named))


def _previous_folders(home: Home) -> list[str]:
    try:
        with os.scandir(plugins_root(home)) as entries:
            names = sorted(e.name for e in entries if _candidate(e.name) and e.is_dir())
    except OSError:
        return []
    return [n for n in names if _previous(plugins_root(home) / n)]


LEFT_OUT_TOLD = "left_out_plugins.json"  # under `<home>/state/`: the left-out plugins the start-up notice named


def previous_api_notice(home: Home) -> str:
    """The start-up notice: one line naming the plugins `previous_api` finds and what to do, and one per left-out
    plugin the profile enables, the first time only (`main` enabled some by default, such as weixin, so a line at
    every start would nag; `hermes plugins list` keeps saying it); "" when there is nothing to say."""
    lines = [f"Not loaded: {name}: {left_out(name)}" for name in _not_yet_told(home)]
    if found := previous_api(home):
        what = WHAT_TO_DO.format(id=found[0] if len(found) == 1 else "<name>")
        lines.insert(0, f"Not loaded: {len(found)} plugin{'s' if len(found) != 1 else ''} written for the previous "
                        f"plugin API ({', '.join(found)}): {what}")
    return "\n".join(lines)


def _not_yet_told(home: Home) -> list[str]:
    enabled = set(enabled_names(home))
    named = [n for n in left_out_here(home) if n in enabled]
    if not named:
        return []
    told: list[str] = []

    def mark(record: dict[str, object]) -> None:
        before = record.get("told")
        if isinstance(before, list):
            told.extend(n for n in before if isinstance(n, str))
        record["told"] = sorted({*told, *named})

    try:
        (home.path / "state").mkdir(parents=True, exist_ok=True)
        update_json(home.path / "state" / LEFT_OUT_TOLD, mark, default=dict)
    except (OSError, CorruptFile):
        return named  # cannot remember: say it again rather than never
    return [n for n in named if n not in told]


def _previous(folder: Path) -> bool:
    return not (folder / "plugin.toml").is_file() and any((folder / old).is_file() for old in PREVIOUS_MANIFESTS)


def _registers(folder: Path, name: str) -> bool:
    """Whether the plugin's Python names a provider *name* (`name="<name>"` beside its profile's fields)."""

    pattern = re.compile(r"\bname\s*=\s*['\"]" + re.escape(name) + r"['\"]\s*,\s*(?:aliases|display_name|api_mode)\b")
    try:
        sources = [p for p in folder.rglob("*.py") if "tests" not in p.relative_to(folder).parts][:200]
        return any(pattern.search(p.read_text(errors="replace")) for p in sources)
    except OSError:
        return False


def scan(home: Home, environ: Mapping[str, str], cwd: Path | None = None) -> tuple[Found, ...]:
    """Every plugin directory in every root, in root order then name order."""
    seen: set[str] = set()
    out: list[Found] = []
    for root, origin in roots(home, environ, cwd):
        for found in _scan_root(root, origin):
            if found.id in seen:
                out.append(Found(found.id, found.path, origin, None,
                                 (f"another plugin with the id {found.id!r} is already installed; this copy is "
                                  "not loaded",)))
                continue
            seen.add(found.id)
            out.append(found)
    out.extend(found for found in _scan_root(bundled_root(), Origin.BUNDLED) if found.id not in seen)
    seen.update(found.id for found in out)
    out.extend(_named_only(home, seen))
    return tuple(out)


def _named_only(home: Home, seen: set[str]) -> list[Found]:
    """What `plugins.enabled` or `plugins.disabled` names with nothing installed under that id: a shipped port,
    loaded from this build (a core-era key's plugin, `google_meet` -> `google-meet`, which `main` installed on
    upgrade; a catalog default this build enabled, `installation.defaults`), or a left-out plugin, listed with
    why. A disabled port stays listed so `hermes plugins enable` finds it again."""
    out = []
    disabled = enabled_names(home, "disabled")
    for name in dict.fromkeys((*enabled_names(home), *disabled)):
        if name in seen or not _candidate(name):
            continue
        if (port := port_of(name)) is not None and (found := read(port, Origin.PORT)) is not None:
            out.append(found)
        elif name not in disabled and (reason := left_out(name)):
            out.append(Found(name, plugins_root(home) / name, Origin.USER, None, (reason,), left_out=True))
    return out


def _candidate(name: str) -> bool:
    return not name.startswith((".", "_")) and name not in _NOT_PLUGINS


def _scan_root(root: Path, origin: Origin) -> list[Found]:
    try:
        names = sorted(entry.name for entry in os.scandir(root) if _candidate(entry.name) and entry.is_dir())
    except OSError:
        return []
    out = []
    for name in names:
        found = read(root / name, origin)
        if found is not None and found.previous_api and origin is Origin.USER and (port := port_of(name)):
            found = _port(name, port, found)
        if found is not None:
            out.append(found)
    return out


def _port(name: str, port: Path, previous: Found) -> Found:
    """The shipped port standing in for the user's previous-API plugin *name*: same id, so the same on/off
    lists, settings and data folder; the user's directory is left as it is (`main` still finds it there)."""
    found = read(port, Origin.PORT)
    if found is None or found.manifest is None or found.problems or found.id != name:
        return previous
    return found


def read(path: Path, origin: Origin) -> Found | None:
    """The plugin at *path*, or None when the directory is not a plugin at all."""
    from hermes_plugin import MANIFEST_NAME, ManifestError, load_manifest

    name = path.name
    if not (path / MANIFEST_NAME).is_file():
        if any((path / old).is_file() for old in PREVIOUS_MANIFESTS) and (reason := left_out(name)):
            return Found(name, path, origin, None, (reason,), previous_api=True, left_out=True)
        if any((path / old).is_file() for old in PREVIOUS_MANIFESTS):
            return Found(name, path, origin, None, ("written for the previous plugin API (plugin.yaml); it needs "
                                                    f"porting to plugin.toml: `hermes plugins doctor {name}` shows "
                                                    "what porting it takes",), previous_api=True)
        return None
    try:
        manifest = load_manifest(path)
    except ManifestError as error:
        return Found(name, path, origin, None, tuple(str(p) for p in error.problems))
    if manifest.id != name:
        return Found(name, path, origin, manifest,
                     (f"the directory is named {name!r} but plugin.toml says id = {manifest.id!r}; they must match",))
    return Found(name, path, origin, manifest)


def left_core_hint(home: Home, provider: str) -> str:
    """`main`'s sentence for a provider that left its core when no plugin of the profile serves it (its
    `left_core_migration/hints.py` `provider_install_hint`): install the plugin; enable it when the profile has it
    disabled; update it when the profile has it on but it did not load. "" for any other provider."""
    found = left_core_sentence(provider)
    if found is None:
        return ""
    label, plugin = found
    moved = f"{label} moved out of core into the '{plugin}' plugin"
    present = (plugins_root(home) / plugin).is_dir() or port_of(plugin) is not None
    if present and plugin in enabled_names(home, "disabled"):
        return f"{moved}, which is installed but disabled: run `hermes plugins enable {plugin}`."
    if (plugins_root(home) / plugin).is_dir() and plugin in enabled_names(home):
        return (f"{moved}, which is installed but failed to load: run `hermes plugins update {plugin}`, or see "
                "`hermes logs` for the cause.")
    return f"{moved}: install it with `hermes plugins install {plugin}`."
