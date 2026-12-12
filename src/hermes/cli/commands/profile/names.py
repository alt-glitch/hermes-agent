"""Profile CLI diagnostics, metadata and home initialization."""

import re
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from hermes.core.profiles import names


class Refused(Exception):
    """A verb refuses: *message* is printed as is; *stream* is where the old command printed it."""

    def __init__(self, message: str, *, code: int = 1, stderr: bool = False) -> None:
        super().__init__(message)
        self.message, self.code, self.stderr = message, code, stderr

    def report(self) -> int:
        (sys.stderr if self.stderr else sys.stdout).write(self.message + "\n")
        return self.code


def write_wrapper(alias: str, profile: str, environ: Mapping[str, str]) -> Path | None:
    try:
        return names.write_wrapper(alias, profile, environ)
    except names.WrapperError as error:
        print(error)
        return None


# --- profile.yaml -----------------------------------------------------------------------------------

_WIDTH = 80  # the old writer folds a plain scalar past this column, as its YAML emitter does


def read_meta(home: Path) -> dict[str, Any]:
    """profile.yaml as a mapping ({} when absent, unreadable or not a mapping)."""
    from hermes.core.config import yaml

    try:
        return yaml.parse((home / "profile.yaml").read_bytes().decode("utf-8-sig"))
    except (OSError, UnicodeDecodeError, yaml.YamlError):
        return {}


def write_meta(home: Path, meta: Mapping[str, Any]) -> None:
    """Replace profile.yaml with *meta*, keys in order, laid out as the old writer laid it out."""
    from hermes.core import fs

    fs.atomic_write(home / "profile.yaml", render_meta(meta))


def render_meta(meta: Mapping[str, Any]) -> str:
    from hermes.cli.context import NotBuilt
    from hermes.core.config import yaml

    out = []
    for key, value in meta.items():
        line = yaml.render({key: value})
        if isinstance(value, str) and line == f"{key}: {value}\n":
            line = _folded(key, value)
        elif max(len(part) for part in line.splitlines()) > _WIDTH:
            raise NotBuilt("hermes profile (a long quoted value in profile.yaml)")
        out.append(line)
    return "".join(out)


def _folded(key: str, text: str, indent: int = 2) -> str:
    """`key: text` with a line break where the old emitter put one: before a word that would end past
    the width (unless the line holds only indentation), and at a single space once the width is reached."""
    out, column = [f"{key}: "], len(key) + 2
    for index, chunk in enumerate(re.split(r"( +)", text)):
        if not chunk:
            continue
        if index % 2:  # a run of spaces
            if len(chunk) == 1 and column >= _WIDTH:
                out.append("\n" + " " * indent)
                column = indent
            else:
                out.append(chunk)
                column += len(chunk)
            continue
        if len(chunk) + column > _WIDTH and column > indent:
            out.append("\n" + " " * indent)
            column = indent
        out.append(chunk)
        column += len(chunk)
    return "".join(out) + "\n"


# --- the home skeleton ------------------------------------------------------------------------------


def initialize_home(home: Path) -> None:
    """The layout every Hermes home has once something ran in it (`hermes.core.home.initialize`)."""
    from hermes.agent.prompt import DEFAULT_IDENTITY, SEEDED_SOULS
    from hermes.core.home import initialize

    initialize(home, DEFAULT_IDENTITY, seeded=SEEDED_SOULS)
