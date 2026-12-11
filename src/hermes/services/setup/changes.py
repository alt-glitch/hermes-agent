"""What an answer writes, as values. `Files.apply` (in `_files`) is the one place they reach the disk.

A route is one value (`SetRoute`): provider, model, base URL and API mode are written together and the
previous route's credential pointers go with the old value (ROUTE-SWITCH-STALE). A secret is only ever a
`SetEnv` into `.env`; `SetValue` refuses a path the config schema marks secret and a value shaped like a
key, so nothing a person types as a secret lands in `config.yaml` (SECRET-ROUTING).
"""

from __future__ import annotations

from dataclasses import dataclass

from hermes.core.ids import ModelId, ProviderId
from hermes.core.secret import Secret
from hermes.services.setup.steps import EnvName

Scalar = str | int | float | bool
Value = Scalar | tuple[str, ...]  # a list of strings (toolset names) is the only non-scalar setup writes
Path = tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SetRoute:
    provider: ProviderId
    model: ModelId
    base_url: str | None
    api_mode: str | None


@dataclass(frozen=True, slots=True)
class SetEnv:
    name: EnvName
    value: str


@dataclass(frozen=True, slots=True)
class SetKey:
    """A credential into `.env`: the only change that carries a `Secret`, revealed by the writer alone."""

    name: EnvName
    value: Secret


@dataclass(frozen=True, slots=True)
class ClearEnv:
    """Remove the variable from `.env` (an empty `SetEnv` keeps `NAME=` as `main` does on [C]lear)."""

    name: EnvName


@dataclass(frozen=True, slots=True)
class SetValue:
    """A setting. Like `main`'s save, a value equal to its default is not written unless the file already
    has it or `always` (an answer that must stay visible, as the shared-metrics "no")."""

    path: Path
    value: Value
    always: bool = False


@dataclass(frozen=True, slots=True)
class DropValue:
    path: Path


@dataclass(frozen=True, slots=True)
class Stamp:
    """A save with nothing else to write: a config file that does not exist yet is created holding only
    `_config_version` (as `main`'s save at the end of a section)."""


@dataclass(frozen=True, slots=True)
class Reset:
    """`--reset`: every setting back to its default; comments and settings already at their default stay."""


Change = SetRoute | SetEnv | SetKey | ClearEnv | SetValue | DropValue | Stamp | Reset


class SecretInConfig(ValueError):
    """A change tried to put a secret into `config.yaml`."""
