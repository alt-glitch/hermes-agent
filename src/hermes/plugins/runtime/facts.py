"""What a plugin's `[[cli]]` command may ask the terminal and Hermes (API 1.6): `CliContext.ui`, `.models`,
`.profiles`. The pickers are the ones `hermes setup` draws (`services.setup.menu`); the model facts are the model
layer's own (`hermes.model.inventory`, its picker catalog and effort ladders), so a plugin's editor never carries a
copy of Hermes' provider catalog (`main`'s inventory.build_aux_picker_rows, prompt_model_selection).
"""

import getpass
from collections.abc import Mapping, Sequence
from typing import Any

from hermes_plugin import Choice, Profiles, ProviderRow

from hermes.core.home import Home
from hermes.model import Catalog, inventory, models, supported_efforts
from hermes.services.setup.menu import CANCEL, Nav
from hermes.services.setup.menu import Choice as Menu


class TerminalUI:
    """`hermes_plugin.CliUI` on this process's terminal (only made when stdin is one)."""

    def choose(self, title: str, choices: Sequence[Choice], *, selected: str = "") -> str | None:
        if not choices:
            return None
        start = next((i for i, c in enumerate(choices) if c.value == selected), 0)
        picked = Menu(title, [_label(c) for c in choices], selected=start).pick()
        return None if isinstance(picked, Nav) else choices[picked].value

    def checklist(self, title: str, choices: Sequence[Choice], *,
                  selected: Sequence[str] = ()) -> tuple[str, ...] | None:
        menu = Menu(title, [_label(c) for c in choices],
                    chosen={i for i, c in enumerate(choices) if c.value in selected})
        picked = menu.pick_many()
        return None if picked is CANCEL or isinstance(picked, Nav) else tuple(choices[i].value for i in sorted(picked))

    def ask(self, prompt: str, *, default: str = "", secret: bool = False) -> str | None:
        shown = f"{prompt} [{default}]: " if default and not secret else f"{prompt}: "
        try:
            answer = getpass.getpass(shown) if secret else input(shown)
        except (EOFError, KeyboardInterrupt):
            return None
        return answer.strip() or default

    def confirm(self, prompt: str, *, default: bool = False) -> bool:
        answer = self.ask(f"{prompt} ({'Y/n' if default else 'y/N'})")
        if not answer:
            return default
        return answer.lower() in ("y", "yes")


def _label(choice: Choice) -> str:
    return f"{choice.label}  {choice.description}" if choice.description else choice.label


class HostModelFacts:
    """`hermes_plugin.ModelFacts` for one profile."""

    def __init__(self, home: Home, config: Mapping[str, Any], environ: Mapping[str, str],
                 table: Catalog | None = None) -> None:
        self._home, self._tree, self._environ, self._table = home, config, environ, table

    def providers(self) -> tuple[ProviderRow, ...]:
        view = inventory(self._home.path, self._tree, self._environ, table=self._table)
        rows = [ProviderRow(p.id, p.label) for p in view.picker if p.configured]
        rows += [ProviderRow(p.id, p.label) for p in view.configured if p not in view.picker]
        for name, entry in self._custom().items():
            rows.append(ProviderRow(name, str(entry.get("name") or name), custom=True,
                                    base_url=str(entry.get("base_url") or entry.get("api") or "")))
        return tuple(rows)

    def _custom(self) -> Mapping[str, Mapping[str, Any]]:
        section = self._tree.get("providers")
        return {str(k): v for k, v in section.items() if isinstance(v, Mapping)} if isinstance(section, Mapping) \
            else {}

    def models(self, provider: str) -> tuple[str, ...]:
        if provider in self._custom():
            listed = self._custom()[provider].get("models")
            return tuple(str(m) for m in listed) if isinstance(listed, list) else ()
        return models(provider)

    def efforts(self, provider: str, model: str) -> tuple[str, ...]:
        return tuple(level for level in supported_efforts(provider, model) if level != "none")

    def known(self, provider: str) -> bool:
        if provider in self._custom():
            return True
        view = inventory(self._home.path, self._tree, self._environ, table=self._table)
        return view.get(provider) is not None


def profiles(home: Home) -> Profiles:
    names = sorted({"default", *(p.name for p in home.store.profiles())})
    return Profiles(tuple(names), home.profile.name)
