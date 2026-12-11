"""`<profile>/plugins/.install-metadata.json`: what Hermes installed, from where, at which revision.

The file and its keys are `main`'s (`hermes_cli/plugins_cmd_git.py:34-72`, `plugins_cmd_install.py:615-641`),
kept so a profile's provenance survives the move: one row per installed directory name with `source`
(where it came from, credentials never stored), `revision` (the commit or content digest installed),
`pinned` (an update does not move it without being asked) and, for catalog installs, `catalog`
(`name`, `repo`, `tier`, `pin`, `sha`). The installer's own record is the only provenance Hermes trusts:
nothing in a plugin's tree can claim where it came from (`main`'s 77f80d31ee).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from hermes.core.fs import MISSING, Corrupt, read_json, update_json

RECORDS_NAME = ".install-metadata.json"


@dataclass(frozen=True, slots=True)
class CatalogPin:
    name: str
    repo: str
    tier: str
    pin: str
    sha: str


@dataclass(frozen=True, slots=True)
class Record:
    source: str
    revision: str
    pinned: bool = False
    subdir: str = ""
    catalog: CatalogPin | None = None

    @classmethod
    def parse(cls, raw: Any) -> Record | None:
        if not isinstance(raw, dict) or not isinstance(raw.get("source"), str):
            return None
        source, _, subdir = raw["source"].partition("#")
        catalog = raw.get("catalog")
        pin = None
        if isinstance(catalog, dict):
            pin = CatalogPin(*(str(catalog.get(k) or "") for k in ("name", "repo", "tier", "pin", "sha")))
        return cls(source, str(raw.get("revision") or ""), raw.get("pinned") is True, subdir, pin)

    def to_json(self) -> dict[str, Any]:
        row: dict[str, Any] = {"source": f"{self.source}#{self.subdir}" if self.subdir else self.source,
                               "revision": self.revision, "pinned": self.pinned}
        if self.catalog is not None:
            c = self.catalog
            row["catalog"] = {"name": c.name, "repo": c.repo, "tier": c.tier, "pin": c.pin, "sha": c.sha}
        return row


def path(plugins_root: Path) -> Path:
    return plugins_root / RECORDS_NAME


def read(plugins_root: Path) -> Mapping[str, Record]:
    """Every readable row; a missing or corrupt file reads as no rows (listing must never fail on it)."""
    data = read_json(path(plugins_root))
    if data is MISSING or isinstance(data, Corrupt) or not isinstance(data, dict):
        return {}
    rows = {name: Record.parse(raw) for name, raw in data.items()}
    return {name: row for name, row in rows.items() if row is not None}


def put(plugins_root: Path, name: str, record: Record) -> None:
    def change(data: dict[str, Any]) -> dict[str, Any]:
        return {**data, name: record.to_json()}

    _update(plugins_root, change)


def drop(plugins_root: Path, name: str) -> None:
    def change(data: dict[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in data.items() if k != name}

    _update(plugins_root, change)


def _update(plugins_root: Path, change: Any) -> None:
    plugins_root.mkdir(parents=True, exist_ok=True)
    update_json(path(plugins_root), lambda data: change(data if isinstance(data, dict) else {}), default=dict)
