"""The profile a call is for, as the domain modules (pairing, privacy, bridge) take it: its home, its secrets
through Hermes' secret scope, and the `platforms.push` settings of its config.yaml."""

from dataclasses import dataclass
from pathlib import Path

from hermes_plugin import Plugin
from ruamel.yaml import YAML, YAMLError

PUSH_SECRETS = ("HERMES_MOBILE_PUSH_RELAY_URL", "HERMES_MOBILE_PUSH_INSTALL_KEY")


@dataclass(frozen=True, slots=True)
class Profile:
    plugin: Plugin

    @property
    def path(self) -> Path:
        return self.plugin.home

    @property
    def name(self) -> str:
        return self.plugin.profile

    def secret(self, name: str) -> str:
        return self.plugin.secret(name) or ""

    def push_config(self) -> dict:
        """`platforms.push` of the profile's config.yaml: its top-level keys, then its `extra:` table (which wins
        on a clash), as the gateway reads a platform's settings. Empty when the file or section is not there."""
        try:
            document = YAML(typ="safe").load((self.path / "config.yaml").read_text(encoding="utf-8")) or {}
        except (OSError, YAMLError):
            return {}
        platforms = document.get("platforms") if isinstance(document, dict) else None
        section = platforms.get("push") if isinstance(platforms, dict) else None
        if not isinstance(section, dict):
            return {}
        extra = section.get("extra")
        return {**{k: v for k, v in section.items() if k != "extra"}, **(extra if isinstance(extra, dict) else {})}
