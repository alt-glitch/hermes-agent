"""The slash commands, as data: one row per command (`commands.json`), and the retired names.

Every surface (the REPL, the terminal UI, messaging) resolves typed names here, so a name means
one command everywhere and a retired name runs nothing anywhere.

`terminal_ui_hidden` lists the names (commands and aliases) main's terminal UI does not offer in
its palette although they run in the terminal (captured from main's palette,
`contracts/tui/palette-rows/`).
"""

import enum
import json
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cache
from importlib.resources import files
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from hermes.core.i18n import Strings


class Surface(enum.StrEnum):
    """Where a command runs: only in the terminal, only in messaging, or on both."""

    CLI = "cli"
    GATEWAY = "gateway"
    ALL = "all"


class Busy(enum.StrEnum):
    """What a command does while a turn runs: refused, run alongside, or run after interrupting it."""

    REJECT = "reject"
    DISPATCH = "dispatch"
    INTERRUPT_THEN_DISPATCH = "interrupt_then_dispatch"


@dataclass(frozen=True, slots=True)
class SlashCommand:
    name: str
    description: str          # English; `slash.<name>.description` in a catalog translates it
    category: str
    aliases: tuple[str, ...] = ()
    args: str = ""             # the usage hint after the name: `[name]`, `<prompt>`
    subcommands: tuple[str, ...] = ()
    surfaces: Surface = Surface.ALL
    busy: Busy = Busy.REJECT
    extra: Mapping[str, Any] | None = None   # desktop and gateway metadata, passed through

    def runs_on(self, surface: Surface) -> bool:
        return self.surfaces is Surface.ALL or self.surfaces is surface

    def describe(self, labels: Strings) -> str:
        return labels.get(f"slash.{self.name}.description") or self.description

    @property
    def names(self) -> tuple[str, ...]:
        return (self.name, *self.aliases)


def normalize(name: str) -> str:
    """The lookup key of a typed name: no slash, lowercase, `_` spelled `-` (Telegram cannot send `-`)."""
    return name.strip().lstrip("/").lower().replace("_", "-")


@dataclass(frozen=True, slots=True)
class Registry:
    commands: tuple[SlashCommand, ...]
    retired: Mapping[str, str]            # old name -> the invocation that replaced it
    lookup: Mapping[str, SlashCommand]    # every name and alias, normalized
    terminal_ui_hidden: frozenset[str] = frozenset()

    @classmethod
    def of(cls, commands: tuple[SlashCommand, ...], retired: Mapping[str, str],
           terminal_ui_hidden: frozenset[str] = frozenset()) -> Registry:
        lookup = {normalize(key): command for command in commands for key in command.names}
        return cls(commands, retired, lookup, terminal_ui_hidden)

    def resolve(self, name: str) -> SlashCommand | None:
        return self.lookup.get(normalize(name))

    def replacement(self, name: str) -> str | None:
        """What replaced a retired *name*, or None when it is not retired."""
        return self.retired.get(normalize(name))

    def shared(self, command: SlashCommand) -> bool:
        """Offered on every surface: a command messaging runs too (main's gateway-known commands,
        a terminal command whose messaging use a config key can switch on included)."""
        return command.surfaces is Surface.ALL or (command.surfaces is Surface.CLI and bool(
            command.extra and command.extra.get("gateway_gate")))

    def gateway(self, config: Mapping[str, object]) -> tuple[SlashCommand, ...]:
        """Commands available to messaging, including the terminal commands this profile opted into."""
        from hermes.core.scalars import parse_bool

        visible = []
        for command in self.commands:
            gate = (command.extra or {}).get("gateway_gate")
            if command.runs_on(Surface.GATEWAY) or (gate and parse_bool(_dotted(config, gate), default=False)):
                visible.append(command)
        return tuple(visible)

    def by_category(self, surface: Surface) -> dict[str, list[SlashCommand]]:
        grouped: dict[str, list[SlashCommand]] = {}
        for command in self.commands:
            if command.runs_on(surface):
                grouped.setdefault(command.category, []).append(command)
        return grouped


_FIELDS = frozenset(SlashCommand.__slots__)  # type: ignore[attr-defined]


@cache
def registry() -> Registry:
    raw = json.loads(files("hermes.slash").joinpath("commands.json").read_text(encoding="utf-8"))
    return Registry.of(tuple(_row(row) for row in raw["commands"]), dict(raw["retired"]),
                       frozenset(raw.get("terminal_ui_hidden", ())))


def _row(row: dict[str, Any]) -> SlashCommand:
    extra = {key: value for key, value in row.items() if key not in _FIELDS}
    return SlashCommand(
        name=row["name"], description=row["description"], category=row["category"],
        aliases=tuple(row.get("aliases", ())), args=row.get("args", ""),
        subcommands=tuple(row.get("subcommands", ())), surfaces=Surface(row.get("surfaces", "all")),
        busy=Busy(row.get("busy", "reject")), extra=extra or None)


def _dotted(config: Mapping[str, object], dotted: str) -> object:
    node: object = config
    for key in dotted.split("."):
        if not isinstance(node, Mapping):
            return None
        node = node.get(key)
    return node
