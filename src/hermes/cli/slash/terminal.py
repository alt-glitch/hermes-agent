"""`/version` and `/skin`: answers that need the terminal's own facts (the install stamp, the REPL's
skins). `/skin <name>` switches now and saves `display.skin`."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from hermes.slash import Call, Effect, Line, Reply, Span, indent, save

# main's built-in skins in the order it lists them (the files carry no order).
_SKIN_ORDER = ("default", "ares", "mono", "slate", "daylight", "warm-lightmode", "poseidon", "sisyphus", "charizard")


def version(call: Call) -> Reply:
    """What `hermes --version` prints: label, install, Python, SDK, then the update status."""
    import os

    from hermes.cli.commands.version import report

    # This tree is the install: src/hermes/cli/slash/terminal.py.
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.realpath(__file__))))))
    return Reply.say(*report(root, call.host.home, call.host.environ))


def _skins(call: Call) -> list[tuple[str, str, bool]]:
    """(name, description, from the profile's skins/) for every skin: built-ins first, in main's
    order, then the profile's own whose name no built-in has."""
    from hermes.cli.repl import skins

    names = skins.builtin_names()
    found = [(name, skins.load(name).description, False)
             for name in sorted(names, key=lambda n: (_SKIN_ORDER.index(n) if n in _SKIN_ORDER else 99, n))]
    folder = call.host.home.path / "skins"
    for path in sorted(folder.glob("*.yaml")) if folder.is_dir() else ():
        data = _yaml(path)
        if data is not None:
            name = str(data.get("name", path.stem))
            if all(name != known for known, _, _ in found):
                found.append((name, str(data.get("description", "")), True))
    return found


def _yaml(path: Any) -> Mapping[str, Any] | None:
    from hermes.core.config import yaml

    try:
        data = yaml.parse(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YamlError):
        return None
    return data if isinstance(data, Mapping) and data else None


def skin(call: Call) -> Reply:
    """Bare: the current skin and every skin. `/skin <name>`: switch to it and save it."""
    t, wanted = call.host.strings, call.args.lower()
    listed = _skins(call)
    if not wanted:
        current = str(call.host.setting("skin") or "default")
        lines: list[Line] = [(), indent(t("cli.commands.skin.current", name=current)),
                             indent(t("cli.commands.skin.available_header"))]
        lines += [(Span(f"   {' ●' if name == current else '  '} {name}{' (user)' if user else ''} — {text}"),)
                  for name, text, user in listed]
        return Reply((*lines, (), indent(t("cli.commands.skin.usage")),
                      indent(t("cli.commands.skin.custom_hint", dir=_shown_home(call))), ()))
    names = sorted(name for name, _, _ in listed)
    if wanted not in names:
        return Reply.indented(t("cli.commands.skin.unknown", name=wanted),
                              t("cli.commands.skin.available", names=", ".join(names)))
    call.host.set_setting("skin", wanted)
    saved = t("cli.commands.skin.saved_suffix") if save(call.host, ("display", "skin"), wanted) else ""
    return Reply.indented(t("cli.commands.skin.set_to", name=wanted, saved=saved), t("cli.commands.skin.banner_note"),
                          t("cli.commands.skin.colors_updated"), effect=Effect.SETTING, payload="skin")


def _shown_home(call: Call) -> str:
    home, user = call.host.home.path, call.host.environ.get("HOME")
    return "~/" + home.relative_to(user).as_posix() if user and home.is_relative_to(user) else str(home)
