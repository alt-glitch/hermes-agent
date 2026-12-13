"""Skins: colors, branding, spinner faces and art as data (`main`'s `hermes_cli/skin_engine.py`). A skin is
`<home>/skins/<name>.yaml`, else the built-in `<name>.yaml` beside this module, else `default`; its `colors`,
`spinner` and `branding` sections fill in from the default skin's; `light_colors` and `dark_colors` are what a
light or a dark terminal prefers over `colors`."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from importlib.resources import files
from pathlib import Path
from typing import Any

from hermes.core.config import yaml

__all__ = ["ORDER", "Skin", "builtin_names", "builtin_order", "load"]


@dataclass(frozen=True, slots=True)
class Skin:
    name: str
    description: str = ""
    colors: Mapping[str, str] = field(default_factory=dict)
    light_colors: Mapping[str, str] = field(default_factory=dict)
    dark_colors: Mapping[str, str] = field(default_factory=dict)
    spinner: Mapping[str, Any] = field(default_factory=dict)
    branding: Mapping[str, str] = field(default_factory=dict)
    tool_prefix: str = "┊"
    tool_emojis: Mapping[str, str] = field(default_factory=dict)
    banner_logo: str = ""
    banner_hero: str = ""

    def color(self, key: str, fallback: str = "") -> str:
        return self.colors.get(key, fallback)

    def brand(self, key: str, fallback: str = "") -> str:
        return self.branding.get(key, fallback)


# main's built-in skins in the order it lists them (the files carry no order).
ORDER = ("default", "ares", "mono", "slate", "daylight", "warm-lightmode", "poseidon", "sisyphus", "charizard")


def builtin_order() -> list[str]:
    """The built-in skins: main's in its order, then any other file here by name."""
    return sorted(builtin_names(), key=lambda n: (ORDER.index(n) if n in ORDER else len(ORDER), n))


def builtin_names() -> list[str]:
    return sorted(entry.name.removesuffix(".yaml") for entry in files(__name__).iterdir()
                  if entry.name.endswith(".yaml"))


def _read(text: str) -> dict[str, Any] | None:
    try:
        data = yaml.parse(text)
    except yaml.YamlError:
        return None
    return data if isinstance(data, dict) else None


def _builtin(name: str) -> dict[str, Any] | None:
    resource = files(__name__).joinpath(f"{name}.yaml")
    return _read(resource.read_text(encoding="utf-8")) if resource.is_file() else None


def load(name: str, home: Path | None = None) -> Skin:
    user = home / "skins" / f"{name}.yaml" if home is not None else None
    data = None
    if user is not None and user.is_file():
        try:
            data = _read(user.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            data = None
    data = data or _builtin(name) or _builtin("default") or {}
    default = _builtin("default") or {}

    def section(key: str) -> dict[str, Any]:
        value = data.get(key)
        return value if isinstance(value, dict) else {}

    def merged(key: str) -> dict[str, Any]:
        base = default.get(key)
        return {**(base if isinstance(base, dict) else {}), **section(key)}

    return Skin(name=str(data.get("name", name)), description=str(data.get("description", "")),
                colors=merged("colors"), light_colors=section("light_colors"), dark_colors=section("dark_colors"),
                spinner=merged("spinner"),
                branding=merged("branding"), tool_prefix=str(data.get("tool_prefix", default.get("tool_prefix", "┊"))),
                tool_emojis=section("tool_emojis"), banner_logo=str(data.get("banner_logo", "")),
                banner_hero=str(data.get("banner_hero", "")))
