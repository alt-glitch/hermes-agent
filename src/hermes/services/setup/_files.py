"""What setup writes, and only through the kernel's and the model layer's stores.

`config.yaml` through `ConfigStore` (locked, spliced, owner-only when new), `.env` through its
`update_env`, `auth.json` through `AuthStore.transact`. A config file setup creates gets what `main`
gives a new file: `_config_version` after the model section, then the commented tail of
`config_tail.txt` (`main`'s text, carried as data).
"""

from __future__ import annotations

from collections.abc import Mapping
from importlib import resources
from pathlib import Path
from typing import Any

from hermes.core.config.migrations import CONFIG_VERSION
from hermes.core.config.store import ConfigStore


_ENDPOINT_FIELDS = ("api_key", "api", "key_env", "api_key_env")


class Files:
    def __init__(self, home: Path) -> None:
        self.home = home
        self.store = ConfigStore(home)
        self.created = False  # this run created config.yaml: `finish` adds main's commented tail

    def _section(self, name: str) -> dict[str, Any]:
        value = self.store.user().get(name)
        if isinstance(value, dict):
            return dict(value)
        return {"default": value} if name == "model" and value else {}

    def model_section(self) -> dict[str, Any]:
        return self._section("model")

    def agent_section(self) -> dict[str, Any]:
        return self._section("agent")

    def env_value(self, name: str, environ: Mapping[str, str]) -> str:
        if not name:
            return ""
        return self.store.env().get(name) or environ.get(name, "")

    def save_env(self, name: str, value: str) -> None:
        self.store.update_env(lambda env: env.set(name, value))

    def save_model(self, model: str, provider: str, base_url: str | None, api_mode: str | None) -> None:
        """`main`'s order: default, provider, base_url, api_mode (dropped when the runtime should
        detect it); a new file is stamped and gets the commented tail."""
        fresh = not self.store.config_path.exists()
        before = self.model_section()

        def change(doc: Any) -> None:
            if not isinstance(doc.get(("model",)), dict):  # a new section is written whole, in block style
                section = {"default": model, "provider": provider}
                section.update({"base_url": base_url} if base_url is not None else {})
                section.update({"api_mode": api_mode} if api_mode is not None else {})
                doc.set(("model",), section)
            doc.set(("model", "default"), model)
            doc.set(("model", "provider"), provider)
            if base_url is not None:
                doc.set(("model", "base_url"), base_url)
            if api_mode is not None:
                doc.set(("model", "api_mode"), api_mode)
            else:
                doc.delete(("model", "api_mode"))
            for stale in _ENDPOINT_FIELDS:  # the previous route's credential pointers (ROUTE-SWITCH-STALE)
                doc.delete(("model", stale))
            if (before.get("provider"), before.get("default")) != (provider, model):
                doc.delete(("model", "context_length"))  # a pin for the model it was set for
            if "_config_version" not in doc.data:  # main stamps every file it saves
                doc.set(("_config_version",), CONFIG_VERSION)

        self.store.update(change)
        self.created = self.created or fresh
        from hermes.model import AuthStore

        def deactivate(document: dict[str, Any]) -> None:
            document.setdefault("version", 1)  # first, as main orders a new file
            document.setdefault("providers", {})
            document["active_provider"] = None

        AuthStore.at(self.home).transact(deactivate)

    def save_effort(self, value: str) -> None:
        self.store.update(lambda doc: doc.set(("agent", "reasoning_effort"), value))

    def finish(self) -> None:
        """Last write of a run that created config.yaml: `main`'s commented tail after every key."""
        if self.created:
            tail = resources.files("hermes.services.setup").joinpath("config_tail.txt").read_text(encoding="utf-8")
            self.store.update(lambda doc: doc.append_comments(tail))
            self.created = False

    def clear_stale_openai_base_url(self) -> str | None:
        provider = str(self.model_section().get("provider") or "").strip().lower()
        stale = self.store.env().get("OPENAI_BASE_URL") if provider not in ("", "custom") else None
        if stale:
            self.save_env("OPENAI_BASE_URL", "")
        return stale
