"""The environment settings shared by config commands and child-process policy."""

import json
from functools import cache
from importlib.resources import files
from typing import Any, NamedTuple

from hermes.core import config


class EnvSetting(NamedTuple):
    """One environment setting Hermes enumerates (`env_settings.json`)."""

    name: str
    category: str
    secret: bool
    advanced: bool
    tools: tuple[str, ...]


@cache
def _env_data() -> dict[str, Any]:
    return json.loads(files(config).joinpath("env_settings.json").read_text(encoding="utf-8"))


@cache
def env_settings() -> tuple[EnvSetting, ...]:
    """The settings `config check` lists, in its order."""
    return tuple(EnvSetting(n, c, s, a, tuple(t)) for n, c, s, a, t in _env_data()["optional"])


@cache
def registered_names() -> frozenset[str]:
    return frozenset(row.name for row in env_settings()).union(_env_data()["extra"])


def is_registered_env_name(name: str) -> bool:
    return name in registered_names() or name.endswith(tuple(_env_data()["self_configuring"]))
