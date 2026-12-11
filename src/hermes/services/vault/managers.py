"""The password managers `main` reads browser logins from beside the local vault, as `hermes vault` sees them.

A manager is installed when its CLI is reachable (`vault.<name>.binary_path` when set, else PATH) and in use unless
`vault.<name>.enabled` is `false` (`main`'s `agent/vault_backends/base.py`: zero configuration on purpose).
"""

import os
import shutil
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from hermes.core.json import JsonValue


class Manager(StrEnum):
    ONEPASSWORD = "onepassword"
    BITWARDEN = "bitwarden"

    @property
    def display_name(self) -> str:
        return {Manager.ONEPASSWORD: "1Password", Manager.BITWARDEN: "Bitwarden"}[self]

    @property
    def binary(self) -> str:
        return {Manager.ONEPASSWORD: "op", Manager.BITWARDEN: "bw"}[self]


class State(StrEnum):
    DETECTED = "detected"
    TURNED_OFF = "turned off"
    NOT_INSTALLED = "not installed"


@dataclass(frozen=True, slots=True)
class Found:
    manager: Manager
    state: State


def _section(vault: Mapping[str, JsonValue], manager: Manager) -> Mapping[str, JsonValue]:
    section = vault.get(manager.value)
    return section if isinstance(section, dict) else {}


def installed(vault: Mapping[str, JsonValue], manager: Manager, environ: Mapping[str, str]) -> bool:
    """A pinned `binary_path` is used as written (missing means not installed, never a PATH fallback)."""
    pinned = str(_section(vault, manager).get("binary_path") or "")
    if pinned:
        if manager is Manager.ONEPASSWORD:
            return os.access(pinned, os.X_OK)
        return Path(pinned).is_file()
    return shutil.which(manager.binary, path=environ.get("PATH")) is not None


def found(vault: Mapping[str, JsonValue], environ: Mapping[str, str]) -> list[Found]:
    """Each manager in `main`'s order with its state."""
    out = []
    for manager in Manager:
        if not installed(vault, manager, environ):
            out.append(Found(manager, State.NOT_INSTALLED))
        elif _section(vault, manager).get("enabled") is False:
            out.append(Found(manager, State.TURNED_OFF))
        else:
            out.append(Found(manager, State.DETECTED))
    return out


__all__ = ["Found", "Manager", "State", "found", "installed"]
