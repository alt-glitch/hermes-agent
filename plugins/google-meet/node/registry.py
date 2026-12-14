"""Local JSON registry of approved remote meet nodes.

``$HERMES_HOME/workspace/meetings/nodes.json``::

    {"nodes": {"<name>": {"url": "ws://host:port", "token": "...", "added_at": <epoch>}}}
"""

import time
from pathlib import Path
from typing import Any

from ..jsonfile import atomic_json_write, read_json


class NodeRegistry:
    """File-backed registry; single writer assumed (the gateway CLI)."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)  # `<profile>/workspace/meetings/nodes.json`

    def _load(self) -> dict[str, dict[str, Any]]:
        """The ``nodes`` map (name → entry); empty when the file is missing or malformed."""
        data = read_json(self.path)
        nodes = data.get("nodes") if isinstance(data, dict) else None
        return nodes if isinstance(nodes, dict) else {}

    def _save(self, nodes: dict[str, dict[str, Any]]) -> None:
        # Owner-only: each token grants full RPC access to a remote meet node.
        atomic_json_write(self.path, {"nodes": nodes}, mode=0o600)

    def get(self, name: str) -> dict[str, Any] | None:
        entry = self._load().get(name)
        return None if entry is None else {"name": name, **entry}

    def add(self, name: str, url: str, token: str) -> None:
        for label, value in (("node name", name), ("url", url), ("token", token)):
            if not isinstance(value, str) or not value:
                raise ValueError(f"{label} must be a non-empty string")
        nodes = self._load()
        nodes[name] = {"url": url, "token": token, "added_at": time.time()}
        self._save(nodes)

    def remove(self, name: str) -> bool:
        nodes = self._load()
        if name not in nodes:
            return False
        del nodes[name]
        self._save(nodes)
        return True

    def list_all(self) -> list[dict[str, Any]]:
        return [{"name": name, **entry} for name, entry in sorted(self._load().items())]

    def resolve(self, chrome_node: str | None) -> dict[str, Any] | None:
        """Named node's entry, or (``chrome_node`` falsy) the sole registered node; None if unknown
        or when zero / several nodes are registered (ambiguous)."""
        if chrome_node:
            return self.get(chrome_node)
        nodes = self.list_all()
        return nodes[0] if len(nodes) == 1 else None
