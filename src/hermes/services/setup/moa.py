"""Mixture of Agents: named presets of reference models (advisers, once per user turn by default) and one
aggregator (the acting model: it runs every step and carries almost all of the cost).

`pick` is `hermes model`'s "Mixture of Agents" row: choose a preset, make it the route (`provider: moa`, the
preset's name as the model; no key, no URL: its slots use providers already set up). `command` is `hermes moa`
(`list`, `delete`, `configure`). `presets` parses the `moa` section once, as `main` reads it: a `presets` map the person
wrote is authoritative (a deleted built-in stays deleted), an absent one is the shipped default, and a slot
missing its provider or model, or naming `moa` itself, is dropped for the preset's default.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from hermes.core.endpoint import provider_id
from hermes.core.ids import model_id
from hermes.core.json import JsonObject
from hermes.services.setup import current
from hermes.services.setup.files import Files
from hermes.services.setup.model_setup import Facts
from hermes.services.setup.changes import Change, DropValue, SetRoute, SetTree, SetValue
from hermes.services.setup.flow import Ctx, Ending, Flow, ask
from hermes.services.setup.steps import Choice, Line, Picked, Tone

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
    def environ(self) -> Mapping[str, str]: ...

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


# -- `hermes moa configure` -----------------------------------------------------------------------------

_SLOT_PROVIDERS_MISSING = "No configured model providers found. Run `hermes model` first."


def _slot_tree(slot: Slot) -> JsonObject:
    tree: JsonObject = {"provider": slot.provider, "model": slot.model}
    if slot.effort:
        tree["reasoning_effort"] = slot.effort
    return tree


def _choices(ctx: Ctx, files: Files) -> tuple[tuple[str, str, tuple[str, ...]], ...]:
    """(provider, label, models) for each provider set up on this home that has models; MoA itself is not one."""
    from hermes.model import inventory

    environ = {**ctx.environ, **files.store.env().raw}
    listed = inventory(files.home, files.store.user(), environ).picker
    return tuple((v.id, v.label, v.models) for v in listed if v.configured and v.id != "moa" and v.models)


def _pick_slot(choices: tuple[tuple[str, str, tuple[str, ...]], ...], base: Slot | None) -> Flow[Slot]:
    start = next((i for i, (slug, _label, _models) in enumerate(choices) if base and slug == base.provider), 0)
    answer = yield from ask(Choice("Select provider", tuple(f"{label}  ({slug})" for slug, label, _m in choices),
                                   start), "moa.slot.provider")
    assert isinstance(answer, Picked)
    slug, _label, models = choices[answer.index]
    start = models.index(base.model) if base and base.model in models else 0
    answer = yield from ask(Choice(f"Select model for {slug}", models, start), "moa.slot.model")
    assert isinstance(answer, Picked)
    return Slot(slug, models[answer.index])


def configure(ctx: Ctx, files: Files, name: str) -> Flow[Ending]:
    """Reference models one at a time ("Add another" / "Done"), then the aggregator, among the providers set
    up here; each pick starts on the preset's current slot. The preset is saved with the rest of it kept."""
    found = presets(files.store.user())
    name = name.strip() or found.default
    present = found.named(name) or found.named(found.default)
    assert present is not None
    ctx.say(f"Configure MoA preset: {name}")
    ctx.say("Pick at least one reference model; choose Done when finished.")
    choices = _choices(ctx, files)
    if not choices:
        ctx.say(_SLOT_PROVIDERS_MISSING, Tone.ERROR)
        return Ending(code=1)
    references: list[Slot] = []
    while True:
        base = present.references[len(references)] if len(references) < len(present.references) else None
        references.append((yield from _pick_slot(choices, base)))
        more = yield from ask(Choice("Add another reference model?", ("Add another", "Done"), 1), "moa.more")
        if isinstance(more, Picked) and more.index == 1:
            break
    ctx.say("Configure aggregator model.")
    ctx.say("The aggregator is the acting model: it runs every tool-loop step, and almost all of the run's cost "
            "lands on its provider.")
    aggregator = yield from _pick_slot(choices, present.aggregator)
    slots: JsonObject = {"reference_models": [_slot_tree(s) for s in references], "aggregator": _slot_tree(aggregator)}
    tree = files.store.user()
    section = tree.get("moa")
    if isinstance(section, Mapping) and isinstance(section.get("presets"), Mapping):
        files.apply(*(SetTree(("moa", "presets", name, key), value) for key, value in slots.items()))
    else:  # the shipped presets are only defaults: written out with the new one, or they would vanish
        whole: JsonObject = {p.name: {"reference_models": [_slot_tree(s) for s in p.references],
                                      "aggregator": _slot_tree(p.aggregator)} for p in found.presets}
        whole[name] = slots
        files.apply(SetTree(("moa", "presets"), whole))
    files.finish()
    model = tree.get("model")
    main = str(model.get("provider") or "").strip().lower() if isinstance(model, Mapping) else ""
    if main and main not in ("moa", "auto") and main != aggregator.provider.lower():
        ctx.say(f"Aggregator is on {aggregator.provider.lower()}; the whole tool loop will be billed there, "
                f"not to {main}.")
    ctx.say(f"Saved MoA preset: {name}")
    for line in describe(files.store.user()):
        ctx.say(line)
    return Ending()


def configure_command(ctx: Invocation) -> int:
    """`hermes moa configure [NAME]`."""
    from hermes.services.setup import terminal
    from hermes.services.setup.flow import Wizard

    run = Ctx(ctx.home.path, ctx.environ)
    name = str(getattr(ctx.args, "name", "") or "")
    wizard = Wizard(run, configure(run, Files(ctx.home.path), name), cancelled=(Line("No change."),))
    return terminal.run(wizard).code
