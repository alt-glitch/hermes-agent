"""The profile's shell-hooks-allowlist.json. Preserve unknown fields and unreadable files."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from hermes.core.fs import FileLock, write_json
from hermes.core.home import Home
from hermes.core.json import JsonArray, JsonObject, as_array, as_object, as_str, parse_object
from hermes.tools.shell_hooks.config import Script


@dataclass(frozen=True, slots=True)
class Approval:
    when: str
    mtime: str


@dataclass(frozen=True, slots=True)
class Consent:
    home: Home

    @property
    def path(self) -> Path:
        return self.home.path / "shell-hooks-allowlist.json"

    def _read(self) -> tuple[JsonObject, JsonArray]:
        if self.path.is_symlink():
            raise ValueError(f"Refusing indirect shell hook approvals at {self.path}")
        try:
            document = parse_object(self.path.read_bytes())
        except FileNotFoundError:
            return {}, []
        items = as_array(document.get("approvals"))
        if items is None:
            raise ValueError(f"Invalid shell hook approvals at {self.path}")
        return document, items

    def entries(self) -> dict[tuple[str, str], Approval]:
        result = {}
        try:
            _, items = self._read()
        except (ValueError, OSError):
            return result
        for item in items:
            row = as_object(item) or {}
            event, command = as_str(row.get("event")), as_str(row.get("command"))
            if event and command:
                result.setdefault((event, command), Approval(as_str(row.get("approved_at")) or "",
                                                             as_str(row.get("script_mtime_at_approval")) or ""))
        return result

    def grant(self, scripts: Iterable[Script], cwd: Path) -> None:
        pending = {s.key: s for s in scripts}
        if not pending:
            return
        self.home.mkdir()
        with FileLock.beside(self.path):
            doc, items = self._read()
            for item in items:
                row = as_object(item) or {}
                key = (as_str(row.get("event")) or "", as_str(row.get("command")) or "")
                pending.pop(key, None)
            if pending:
                now = datetime.now(UTC).isoformat().replace("+00:00", "Z")
                for script in pending.values():
                    items.append({"event": script.event, "command": script.command, "approved_at": now,
                                  "script_mtime_at_approval": script.mtime(cwd)})
                doc["approvals"] = items
                write_json(self.path, doc, mode=0o600, sort_keys=True)

    def revoke(self, command: str) -> int:
        self.home.mkdir()
        with FileLock.beside(self.path):
            doc, items = self._read()
            keep = [item for item in items if (as_object(item) or {}).get("command") != command]
            if len(keep) != len(items):
                doc["approvals"] = keep
                write_json(self.path, doc, mode=0o600, sort_keys=True)
            return len(items) - len(keep)
