"""`hermes model`: choose a provider, give it a key, choose one of its models and a reasoning effort.

    Current model / Active provider -> provider menu (groups open a member menu) -> the provider's
    flow (key: keep / replace / clear, or enter one; base URL; model menu) -> config.yaml, .env,
    auth.json -> reasoning-effort menu

The screens and the files are `main`'s for the same answers. Providers whose flow signs in through a
browser or a cloud SDK are not set up here yet; they are named, with the command that does it.
"""

from __future__ import annotations

import functools
import getpass
import json
from collections.abc import Callable, Mapping
from importlib import resources
from pathlib import Path
from typing import Any, NamedTuple

from hermes.services.setup._files import Files
from hermes.services.setup._menu import CANCEL, Choice, Nav

Say = Callable[[str], None]
_CUSTOM_LABEL, _SKIP_LABEL, _CURRENT = "Enter custom model name", "Skip (keep current)", "  ← currently in use"
_TRAILING = (
    ("custom", "Custom endpoint (enter URL manually)"),
    ("reasoning", "Reasoning effort for the current model..."),
    ("aux-config", "Configure auxiliary models..."),
    ("cancel", "Leave unchanged"),
)


@functools.cache
def picker() -> Mapping[str, Any]:
    """`main`'s provider menu and each provider's key facts (`picker.json`, dumped from `main`)."""
    return json.loads(resources.files("hermes.services.setup").joinpath("picker.json").read_text(encoding="utf-8"))


class Row(NamedTuple):
    key: str  # a provider slug, `group:<id>`, or a trailing action
    label: str
    members: tuple[str, ...] = ()


def rows(active: str) -> tuple[list[Row], int]:
    data, out, default = picker(), [], 0
    for row in data["rows"]:
        if row["kind"] == "group":
            label = f"{row['label']} ▸ ({row['description']})" if row.get("description") else f"{row['label']} ▸"
            key, members = f"group:{row['group_id']}", tuple(row["members"])
            here = active in members
        else:
            key, members = row["slug"], ()
            label = data["providers"].get(key, {}).get("desc") or key
            here = key == active
        if here and active:
            label, default = f"{label}  ← currently active", len(out)
        out.append(Row(key, label, members))
    out.extend(Row(key, label) for key, label in _TRAILING)
    return out, default


class Model:
    """One run of `hermes model` against a home's files."""

    def __init__(
        self,
        files: Files,
        environ: Mapping[str, str],
        say: Say,
        ask: Callable[[str], str | None],
        secret: Callable[[str], str | None],
    ) -> None:
        self.files, self.environ, self.say, self.ask, self.secret = files, environ, say, ask, secret

    def run(self) -> int:
        section = self.files.model_section()
        current = str(section.get("default") or "") or "(not set)"
        active = str(section.get("provider") or "")
        labels = {slug: p["label"] for slug, p in picker()["providers"].items()}
        self.say("")
        self.say(f"  Current model:    {current}")
        self.say(f"  Active provider:  {labels.get(active, active) if active else 'none'}")
        self.say("")
        chosen = self._provider(active)
        if chosen is CANCEL:
            self.say("  No change.")  # main's words for Esc; "Leave unchanged" below has no indent
            return 0
        if chosen is None:
            self.say("No change.")
            return 0
        if chosen == "reasoning":
            self._effort()
            return 0
        assert isinstance(chosen, str)
        provider = picker()["providers"].get(chosen, {})
        if provider.get("flow") not in ("api_key", "openrouter"):
            name = provider.get("label") or chosen
            self.say(
                f"Setting up {name} is not in this build of Hermes yet. Sign in with "
                f"`hermes auth add {chosen}`, then choose its model with `hermes config set model.default MODEL`."
            )
            return 1
        picked = self._api_key_flow(chosen, provider, "" if current == "(not set)" else current)
        if picked:
            self._effort()
        self.files.finish()
        stale = self.files.clear_stale_openai_base_url()
        if stale:
            self.say(
                f"Cleared stale OPENAI_BASE_URL from .env (was: {stale[:40] + '...' if len(stale) > 40 else stale})"
            )
        return 0

    def _provider(self, active: str) -> str | Nav | None:
        """The chosen provider slug or action; CANCEL for Esc; None for "Leave unchanged"."""
        listed, default = rows(active)
        index = Choice("Select provider:", [r.label for r in listed], default).pick()
        if isinstance(index, Nav):
            return CANCEL
        if listed[index].key == "cancel":
            return None
        self.say("")
        row = listed[index]
        if not row.members:
            return row.key
        names = picker()["providers"]
        group = row.label.split(" ▸", 1)[0]
        member = Choice(
            f"Select {group} provider:",
            [names.get(m, {}).get("label", m) for m in row.members],
            row.members.index(active) if active in row.members else 0,
        ).pick()
        if isinstance(member, Nav):
            return CANCEL
        self.say("")
        return row.members[member]

    def _api_key_flow(self, slug: str, provider: Mapping[str, Any], current: str) -> str | None:
        keys, name = provider.get("keys") or [], provider.get("name") or provider.get("label") or slug
        existing = next((v for k in keys if (v := self.files.env_value(k, self.environ))), "")
        if not existing:
            for line in provider.get("hint") or ():
                self.say(line)
        _key, stop = self._key(name, keys[0] if keys else "", existing)
        if stop:
            return None
        base = str(provider.get("base_url") or "")
        if provider.get("flow") == "api_key":
            base = self._base_url(slug, provider, base)
        if "menu" in provider:  # main's offline answer for this provider (models.dev snapshot, curated list)
            ids = list(provider["menu"])
            if provider.get("menu_note"):
                self.say(provider["menu_note"])
        else:
            from hermes.model import models

            ids = list(models(slug))
        picked = self._model_menu(ids, current)
        if not picked:
            self.say("No change.")
            return None
        api_mode = provider.get("api_mode") or None
        self.files.save_model(picked, slug, base, api_mode)
        via = provider.get("name") or provider.get("label") or slug
        self.say(f"Default model set to: {picked} (via {via})")
        return picked

    def _key(self, name: str, variable: str, existing: str) -> tuple[str, bool]:
        """`main`'s key step: first entry, or [K]eep / [R]eplace / [C]lear. Returns (key, stop)."""
        if not existing:
            self.say(f"No {name} API key configured.")
            if not variable:
                return "", True
            entered = self.secret(f"{variable} (or Enter to cancel): ")
            if not entered:
                self.say("Cancelled.")
                return "", True
            self.files.save_env(variable, entered)
            self.say("API key saved.")
            self.say("")
            return entered, False
        self.say(f"  {name} API key: {existing[:8]}... ✓")
        choice = (self.ask("  [K]eep / [R]eplace / [C]lear (default K): ") or "k").strip().lower()
        if choice.startswith("r"):
            entered = self.secret(f"{variable} (or Enter to cancel): ")
            if not entered:
                self.say("  No change.")
                self.say("")
                return existing, False
            self.files.save_env(variable, entered)
            self.say("  API key updated.")
            self.say("")
            return entered, False
        if choice.startswith("c"):
            self.files.save_env(variable, "")
            self.say(f"  API key cleared.  Re-run `hermes setup` to configure {name} again.")
            return "", True
        self.say("")
        return existing, False

    def _base_url(self, slug: str, provider: Mapping[str, Any], default: str) -> str:
        variable = str(provider.get("base_url_env") or "")
        current = self.files.env_value(variable, self.environ) if variable else ""
        if not current:
            section = self.files.model_section()
            if str(section.get("provider") or "").lower() == slug:
                current = str(section.get("base_url") or "")
        effective = current or default
        override = (self.ask(f"Base URL [{effective}]: ") or "").strip()
        if override and variable:
            if not override.startswith(("http://", "https://")):
                self.say("  Invalid URL — must start with http:// or https://. Keeping current value.")
            else:
                self.files.save_env(variable, override)
                return override
        return effective

    def _model_menu(self, ids: list[str], current: str) -> str | None:
        if not ids:
            return (self.ask("Model name: ") or "").strip() or None
        ordered = ([current] if current in ids else []) + [m for m in ids if m != current]
        labels = [m + (_CURRENT if m == current else "") for m in ordered] + [_CUSTOM_LABEL, _SKIP_LABEL]
        index = Choice("Select default model:", labels, 0, searchable=True, back=True).pick()
        if isinstance(index, Nav):
            return None
        self.say("")
        if index < len(ordered):
            return ordered[index]
        if index == len(ordered):
            return (self.ask("Enter model name: ") or "").strip() or None
        return None

    def _effort(self) -> None:
        efforts = list(picker()["efforts"])
        now = str(self.files.agent_section().get("reasoning_effort") or "medium")
        labels = [*efforts, "Disable reasoning", "Skip (keep current)"]
        selected = efforts.index(now) if now in efforts else (len(efforts) if now == "none" else 2)
        index = Choice("Select reasoning effort:", labels, selected, back=True).pick()
        if index is CANCEL or isinstance(index, Nav) or index == len(labels) - 1:
            return
        value = "none" if index == len(efforts) else efforts[index]
        self.files.save_effort(value)
        self.say("Reasoning effort disabled." if value == "none" else f"Reasoning effort set to: {value}")


def ask_line(prompt: str) -> str | None:
    try:
        return input(prompt)
    except EOFError, KeyboardInterrupt:
        print()
        return None


def ask_secret(prompt: str) -> str | None:
    try:
        return getpass.getpass(prompt)
    except EOFError, KeyboardInterrupt:
        print()
        return None


def run(home: Path, environ: Mapping[str, str]) -> int:
    return Model(Files(home), environ, print, ask_line, ask_secret).run()
