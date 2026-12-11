"""Mixture of Agents: named presets of reference models (advisers, once per user turn by default) and one
aggregator (the acting model: it runs every step and carries almost all of the cost).

`pick` is `hermes model`'s "Mixture of Agents" row: choose a preset, make it the route (`provider: moa`, the
preset's name as the model; no key, no URL: its slots use providers already set up). `command` is `hermes moa`
(`list`, `delete`). `presets` parses the `moa` section once, as `main` reads it: a `presets` map the person
wrote is authoritative (a deleted built-in stays deleted), an absent one is the shipped default, and a slot
missing its provider or model, or naming `moa` itself, is dropped for the preset's default.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from hermes.core.endpoint import provider_id
from hermes.core.ids import model_id
from hermes.services.setup import current
from hermes.services.setup._files import Files
from hermes.services.setup._model import Facts
from hermes.services.setup.changes import Change, DropValue, SetRoute, SetValue
from hermes.services.setup.flow import Ctx, Flow, ask
from hermes.services.setup.steps import Choice, Picked

DEFAULT = "default"
_ACTING = "(acting model — runs every step and carries almost all of the cost)"


@dataclass(frozen=True, slots=True)
class Slot:
    provider: str
    model: str
    effort: str = ""  # a reasoning level for this slot, "" for the provider's default

    def __str__(self) -> str:
        return f"{self.provider}:{self.model}"


@dataclass(frozen=True, slots=True)
class Preset:
    name: str
    references: tuple[Slot, ...]
    aggregator: Slot


@dataclass(frozen=True, slots=True)
class Presets:
    default: str
    active: str  # "" when MoA is off in the config
    presets: tuple[Preset, ...]

    def named(self, name: str) -> Preset | None:
        return next((p for p in self.presets if p.name == name), None)


_SHIPPED_REFERENCES = (Slot("openai-codex", "gpt-6.1-sol"), Slot("openrouter", "deepseek/deepseek-v4-pro"))
_SHIPPED_AGGREGATOR = Slot("openrouter", "anthropic/claude-opus-4.8")


def _slot(raw: object) -> Slot | None:
    if not isinstance(raw, Mapping):
        return None
    provider, model = str(raw.get("provider") or "").strip(), str(raw.get("model") or "").strip()
    if not provider or not model or provider.lower() == "moa":
        return None  # incomplete, or MoA inside MoA (a recursive run)
    effort = raw.get("reasoning_effort")
    word = "none" if effort is False else str(effort or "").strip().lower() if effort is not True else ""
    return Slot(provider, model, word)


def _preset(name: str, raw: object) -> Preset:
    section = raw if isinstance(raw, Mapping) else {}
    given = section.get("reference_models")
    listed = [given] if isinstance(given, Mapping) else given if isinstance(given, list) else []
    references = tuple(s for s in map(_slot, listed) if s is not None)
    return Preset(name, references or _SHIPPED_REFERENCES, _slot(section.get("aggregator")) or _SHIPPED_AGGREGATOR)


def presets(tree: Mapping[str, object]) -> Presets:
    """The `moa` section of the user's *tree* (the file, unmerged) as `main` reads it merged."""
    from hermes.core.config import schema

    given = tree.get("moa")
    raw = given if isinstance(given, Mapping) else {}
    listed = raw.get("presets") if "presets" in raw else schema.defaults()["moa"]["presets"]
    found = tuple(_preset(str(name).strip(), value) for name, value in (
        listed.items() if isinstance(listed, Mapping) else ()) if str(name).strip())
    if not found:  # a flat legacy section is the default preset
        found = (_preset(DEFAULT, raw),)
    names = [p.name for p in found]
    default = str(raw.get("default_preset") or "").strip()
    active = str(raw.get("active_preset") or "").strip()
    return Presets(default if default in names else names[0], active if active in names else "", found)


def pick(ctx: Ctx, files: Files, known: Facts, now: current.Current) -> Flow[bool]:
    """Choose a preset; it becomes the route. The breakdown after says who is billed for what."""
    found = presets(files.store.user())
    rows = tuple(f"{p.name}  (acting: {p.aggregator}, {len(p.references)} refs)"
                 + ("  ← default" if p.name == found.default else "") for p in found.presets)
    start = next(i for i, p in enumerate(found.presets) if p.name == found.default)
    answer = yield from ask(Choice("Select a Mixture of Agents preset:", rows, start), "model.moa.preset")
    if not isinstance(answer, Picked):
        ctx.say("No change.")
        return False
    chosen = found.presets[answer.index]
    # a virtual provider: no URL and no key of its own (the slots use providers already set up)
    files.apply(SetRoute(provider_id(known.slug), model_id(chosen.name), None), DropValue(("model", "base_url")))
    ctx.say()
    ctx.say(f"Default model set to: {chosen.name} (via Mixture of Agents)")
    ctx.say(f"  Preset: {chosen.name}")
    ctx.say("  Reference models (advise once per user turn):")
    for index, slot in enumerate(chosen.references, start=1):
        ctx.say(f"    {index}. {slot}")
    ctx.say(f"  Aggregator:  {chosen.aggregator}  {_ACTING}")
    return True


# -- `hermes moa` ---------------------------------------------------------------------------------------


class Home(Protocol):
    @property
    def path(self) -> Path: ...


class Invocation(Protocol):
    """What a command handler is given (the command line's context)."""

    @property
    def home(self) -> Home: ...

    @property
    def args(self) -> object: ...


def _shown(slot: Slot) -> str:
    return f"{slot} [reasoning={slot.effort}]" if slot.effort else str(slot)


def describe(tree: Mapping[str, object]) -> list[str]:
    """`hermes moa list`: every preset, the default starred, and a note when the aggregator bills another
    provider than the main model's."""
    found = presets(tree)
    model = tree.get("model")
    main = str(model.get("provider") or "").strip().lower() if isinstance(model, Mapping) else ""
    out = ["Mixture of Agents presets", f"Default: {found.default}", f"Active in config: {found.active or '(off)'}"]
    for preset in found.presets:
        out += ["", f"{'*' if preset.name == found.default else ' '} {preset.name}",
                "  Reference models (advise once per user turn by default):"]
        out += [f"    {index}. {_shown(slot)}" for index, slot in enumerate(preset.references, start=1)]
        out.append(f"  Aggregator: {_shown(preset.aggregator)} {_ACTING}")
        billed = preset.aggregator.provider.lower()
        if main and main not in ("moa", "auto") and main != billed:
            out.append(f"    note: Aggregator is on {billed}; the whole tool loop will be billed there, "
                       f"not to {main}.")
    return out


def list_command(ctx: Invocation) -> int:
    """`hermes moa` and `hermes moa list`."""
    from hermes.core.config.store import ConfigStore

    for line in describe(ConfigStore(ctx.home.path).user()):
        print(line)
    return 0


def delete_command(ctx: Invocation) -> int:
    """`hermes moa delete NAME`: the preset goes; the default and the active preset move off it. The last
    preset stays (MoA always has one to run)."""
    import sys

    files = Files(ctx.home.path)
    found = presets(files.store.user())
    name = str(getattr(ctx.args, "name", "") or "").strip()
    refusal = ("Usage: hermes moa delete <name>" if not name
               else f"Unknown MoA preset: {name}" if found.named(name) is None
               else "Cannot delete the only MoA preset" if len(found.presets) <= 1 else "")
    if refusal:
        print(refusal, file=sys.stderr)
        return 1
    rest = [p.name for p in found.presets if p.name != name]
    changes: list[Change] = [DropValue(("moa", "presets", name))]
    if found.default == name:
        changes.append(SetValue(("moa", "default_preset"), rest[0], always=True))
    if found.active == name:
        changes.append(SetValue(("moa", "active_preset"), ""))
    files.apply(*changes)
    print(f"Deleted MoA preset: {name}")
    return 0
