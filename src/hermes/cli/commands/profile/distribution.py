"""A profile distribution's manifest (`distribution.yaml` at the profile's root) and `hermes profile info`.

A distribution is a profile installed from a git URL or a folder (`hermes profile install`): its manifest names
it, versions it, says what it needs from the environment and where it came from. The file is parsed once here
into `Manifest`; a file that is not a manifest is a `ManifestError` with `main`'s words.
"""

import sys
from dataclasses import dataclass
from pathlib import Path

from hermes.cli.commands.profile import names
from hermes.cli.context import Context
from hermes.cli.table.profile import ProfileInfo
from hermes.core import home as homes
from hermes.core.config import yaml
from hermes.core.json import JsonValue

MANIFEST = "distribution.yaml"


class ManifestError(ValueError):
    """`distribution.yaml` exists and is not a manifest."""


@dataclass(frozen=True, slots=True)
class EnvRequirement:
    name: str
    description: str
    required: bool
    default: JsonValue


@dataclass(frozen=True, slots=True)
class Manifest:
    name: str
    version: str
    description: str
    hermes_requires: str
    author: str
    license: str
    env_requires: tuple[EnvRequirement, ...]
    source: str
    installed_at: str


def _text(data: dict[str, JsonValue], key: str, default: str = "") -> str:
    return str(data.get(key) or default)   # main's reading: a missing or empty value is the default


def _requirement(entry: JsonValue) -> EnvRequirement:
    if not isinstance(entry, dict):
        raise ManifestError(f"env_requires entry must be a mapping, got {_kind(entry)}")
    name = _text(entry, "name").strip()
    if not name:
        raise ManifestError("env_requires entry missing 'name'")
    required = entry.get("required", True)
    return EnvRequirement(name, _text(entry, "description"), bool(required), entry.get("default"))


def _kind(value: object) -> str:
    return type(value).__name__   # main names the YAML value's Python type


def parse(data: JsonValue) -> Manifest:
    if not isinstance(data, dict):
        raise ManifestError(f"{MANIFEST} must be a mapping, got {_kind(data)}")
    name = _text(data, "name").strip()
    if not name:
        raise ManifestError(f"{MANIFEST} missing 'name'")
    env = data.get("env_requires") or []
    if not isinstance(env, list):
        raise ManifestError("env_requires must be a list")
    owned = data.get("distribution_owned") or []
    if owned and not isinstance(owned, list):
        raise ManifestError("distribution_owned must be a list")
    return Manifest(name, _text(data, "version", "0.1.0"), _text(data, "description"), _text(data, "hermes_requires"),
                    _text(data, "author"), _text(data, "license"), tuple(_requirement(e) for e in env),
                    _text(data, "source"), _text(data, "installed_at"))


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
        raise ManifestError(f"Failed to parse {path}: {error}") from error
    return parse(data or {})


def info_profile(ctx: Context[ProfileInfo]) -> int:
    """`hermes profile info NAME`: the manifest as `main` prints it (`profile_cmd._profile_info`)."""
    raw = ctx.args.profile_name
    try:
        profile = names.parse(raw)
        home = ctx.home.store.home(profile).path
        if not home.is_dir():
            raise ManifestError(names.unknown(profile))
        manifest = read(home)
    except (homes.InvalidProfileName, ManifestError) as error:
        print(f"Error: {error}")
        return 1
    if manifest is None:
        print(f"Profile '{raw}' is not a distribution (no {MANIFEST}).")
        return 0
    out = [f"\nDistribution: {manifest.name}", f"Version:      {manifest.version}"]
    fields = (("Description:  ", manifest.description), ("Author:       ", manifest.author),
              ("License:      ", manifest.license), ("Requires:     Hermes ", manifest.hermes_requires),
              ("Source:       ", manifest.source), ("Installed:    ", manifest.installed_at))
    out += [label + value for label, value in fields if value]
    if manifest.env_requires:
        out.append("\nEnvironment variables:")
        for need in manifest.env_requires:
            line = f"  {need.name} ({'required' if need.required else 'optional'})"
            out.append(line + (f" — {need.description}" if need.description else ""))
            if need.default is not None:
                out.append(f"      default: {_python_text(need.default)}")
    sys.stdout.write("\n".join(out) + "\n\n")
    return 0


def _python_text(value: JsonValue) -> str:
    """How `main` prints a YAML value with `print(f"{value}")`: Python's spelling (`True`, `['a']`)."""
    return str(value)
