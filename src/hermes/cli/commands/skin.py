"""`hermes skin list | use | set`: the skins a profile can pick, switching `display.skin`, and one
colour of a skin changed in place.

`set` on a skin that has no file in the profile's `skins/` (a built-in, or a name nothing defines)
writes `<name>-custom.yaml` holding the whole resolved palette with the one colour changed, and
switches to it, so the built-in stays as it was. A running surface notices the file's new mtime.
"""

import re
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.cli.context import NotBuilt
from hermes.cli.table.skin import Skin, SkinSet, SkinUse
from hermes.core.config.views import DisplaySection

if TYPE_CHECKING:
    from hermes.cli.context import Context

HEX = re.compile(r"#[0-9a-fA-F]{6}")


def main(ctx: Context[Skin]) -> int:
    """Bare `hermes skin` lists the skins (`list`, `use` and `set` are their own paths)."""
    return _list(ctx)


def use(ctx: Context[SkinUse]) -> int:
    _use(ctx, ctx.args.name)
    print(f"✓ active skin → {ctx.args.name} (live within ~1s)")
    return 0


def set_colour(ctx: Context[SkinSet]) -> int:
    return _set(ctx, ctx.args.key, ctx.args.value, ctx.args.skin)


def _list(ctx: Context[object]) -> int:
    active = _active(ctx)
    for name, source, description in listed(ctx.home.path):
        print(f"{'*' if name == active else ' '} {name:<16} {source:<8} {description}")
    return 0


def listed(home: Path) -> list[tuple[str, str, str]]:
    """(name, source, description): the built-ins in main's order, then the profile's own skin
    files (in file-name order) whose name no skin listed before has."""
    from hermes.cli.repl.display import skins

    found = [(name, "builtin", skins.load(name).description) for name in skins.builtin_order()]
    folder = home / "skins"
    for path in sorted(folder.glob("*.yaml")) if folder.is_dir() else ():
        data = _skin_file(path)
        if data is not None:
            name = str(data.get("name", path.stem))
            if all(name != known for known, _, _ in found):
                found.append((name, "user", str(data.get("description", ""))))
    return found


def _skin_file(path: Path) -> Mapping[str, Any] | None:
    """A skin file's data; None for one that does not parse or names no skin (main skips those)."""
    from hermes.core.config import yaml

    try:
        data = yaml.parse(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, yaml.YamlError):
        return None
    return data if isinstance(data, dict) and "name" in data else None


def _active(ctx: Context[object]) -> str:
    from hermes.cli.commands.config.read import load

    return DisplaySection.of(load(ctx).config).skin or "default"


def _use(ctx: Context[object], name: str) -> None:
    from hermes.cli.commands.config.write import set_key

    set_key(ctx, "display.skin", name)


def _set(ctx: Context[object], key: str, value: str, skin: str | None) -> int:
    from hermes.cli.repl.display import skins
    from hermes.core import fs
    from hermes.core.config import yaml

    if not HEX.fullmatch(value):
        print(f"✗ {value!r} is not a #rrggbb hex color", file=sys.stderr)
        return 1
    name = skin or _active(ctx)
    folder = ctx.home.path / "skins"
    path = folder / f"{name}.yaml"
    if path.exists():
        try:
            parsed = yaml.parse(path.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeDecodeError, yaml.YamlError):
            raise NotBuilt(f"hermes skin set (with an unreadable skins/{name}.yaml)") from None
        if parsed is not None and not isinstance(parsed, dict):
            raise NotBuilt(f"hermes skin set (with a skins/{name}.yaml that is not a mapping)")
        data: dict[str, Any] = dict(parsed or {})
        target = name
    else:
        resolved = skins.load(name, ctx.home.path)
        target = f"{name}-custom"
        path = folder / f"{target}.yaml"
        data = {"name": target, "description": f"{name} + custom {key}", "colors": dict(resolved.colors),
                "branding": dict(resolved.branding), "tool_prefix": resolved.tool_prefix}
    colors = data.get("colors")
    data["colors"] = {**(colors if isinstance(colors, dict) else {}), key: value}
    data.setdefault("name", target)
    folder.mkdir(parents=True, exist_ok=True)
    fs.atomic_write(path, yaml.render(data))
    if target != name:
        _use(ctx, target)
    print(f"✓ {key} = {value} in {_shown(ctx)}/skins/{target}.yaml (live within ~1s)")
    return 0


def _shown(ctx: Context[object]) -> str:
    from hermes.core import paths

    account = paths.user_home(ctx.environ)
    try:
        return "~/" + ctx.home.path.relative_to(account).as_posix() if account else str(ctx.home.path)
    except ValueError:
        return str(ctx.home.path)
