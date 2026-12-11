"""Receipts: what a pm operation did, for `hermes pm status`, the desktop app and support.

    <HERMES_HOME>/logs/update_receipts/pm_<UTC>-<kind>-<pid>-<uuid>.json   one per operation
    <HERMES_HOME>/logs/update_receipts/latest.json                          the newest of any kind

The schema is `main`'s (the desktop reads `latest.json`). A receipt is written only when the
operation changed something or failed: a no-op leaves the directory as it was.
"""

from __future__ import annotations

import json
import os
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from pm.disk.fs import atomic_write, locked, read_state

KEEP: Final = 20


def _now() -> str:
    return datetime.now(UTC).isoformat()


@dataclass(slots=True)
class Receipt:
    kind: str
    started_at: str = field(default_factory=_now)
    steps: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[dict[str, str]] = field(default_factory=list)
    venv_rebuild: dict[str, Any] | None = None
    feature_list: list[str] | None = None
    refusal: dict[str, str] | None = None
    changed: bool = False

    def step(self, name: str, ok: bool, detail: str = "") -> None:
        self.steps.append({"name": name, "ok": ok, "detail": detail, "at": _now()})
        self.changed = self.changed or not ok

    def warn(self, message: str) -> None:
        self.warnings.append({"message": message, "at": _now()})

    def body(self, outcome: str, exit_code: int) -> dict[str, Any]:
        return {"schema": 1, "kind": self.kind, "update_id": os.environ.get("HERMES_UPDATE_ID") or None,
                "started_at": self.started_at, "steps": self.steps, "venv_rebuild": self.venv_rebuild,
                "feature_list": self.feature_list, "platform": None, "outcome": outcome,
                "warnings": self.warnings, "refusal": self.refusal, "exit_code": exit_code,
                "finished_at": _now()}

    def finish(self, directory: Path, exit_code: int) -> Path | None:
        """Write the receipt when anything changed or failed; None when there was nothing to say."""
        if not self.changed and exit_code == 0:
            return None
        outcome = "ok" if exit_code == 0 else "failed"
        data = (json.dumps(self.body(outcome, exit_code), indent=2, ensure_ascii=False) + "\n").encode("utf-8")
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        path = directory / f"pm_{stamp}-{self.kind}-{os.getpid()}-{uuid.uuid4().hex}.json"
        directory.mkdir(parents=True, exist_ok=True)
        with locked(directory / ".pm-write.lock"):
            atomic_write(path, data)
            atomic_write(directory / "latest.json", data)
            for old in sorted(directory.glob("pm_*.json"))[:-KEEP]:
                old.unlink(missing_ok=True)
        return path


def status(_args: object) -> int:
    """`hermes pm status`: the newest receipt, or a sentence when there is none."""
    from pm.layout import Layout

    data = latest(Layout.resolve().receipts)
    if data is None:
        print("no pm sync receipt yet (no venv operation has run)")
        return 0
    print(json.dumps(data, indent=2))
    return 0


def latest(directory: Path) -> dict[str, Any] | None:
    found = read_state(directory / "latest.json", lambda value: value if isinstance(value, dict) else _bad())
    return found if isinstance(found, dict) else None


def _bad() -> dict[str, Any]:
    raise ValueError("a receipt is a JSON object")
