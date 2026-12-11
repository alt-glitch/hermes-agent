"""The chain as `hermes fallback` reads, shows and writes it.

The entries are `hermes.model.chain_entries` (the chain the agent walks, as the entries it is made of) and the
declared entries it leaves out are `hermes.model.dropped_entries` (place and reason, never values). A write puts
the chain back whole under `fallback_providers` and drops the legacy `fallback_model`, through setup's writer.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from hermes.core.config.store import ConfigStore
from hermes.core.json import JsonValue
from hermes.model import catalog
from hermes.model.fallback import chain_entries, dropped_entries
from hermes.services.setup.changes import DropValue, SetTree, Stamp
from hermes.services.setup.files import Files

Entry = Mapping[str, object]
Say = Callable[[str], None]

DOCS = "https://hermes-agent.nousresearch.com/docs/user-guide/features/fallback-providers"


@dataclass(frozen=True, slots=True)
class Read:
    """One home's config as read once: the effective tree, its chain, what the chain left out, and the
    environment a turn sees (the launch environment with the home's `.env` over it)."""

    config: Mapping[str, object]
    chain: tuple[dict[str, object], ...]
    dropped: tuple[str, ...]
    environ: Mapping[str, str]


def read(home: Path, environ: Mapping[str, str]) -> Read:
    store = ConfigStore(home)
    seen = {**environ, **store.env().resolve(environ)}
    config = store.load(lookup=seen.get).data
    return Read(config, chain_entries(config), tuple(dropped_entries(config)), seen)


def write(home: Path, chain: Sequence[Entry]) -> None:
    """The chain, whole, as `fallback_providers`; `fallback_model` goes (one key holds the chain). An empty
    chain is written only where the file already holds a list or a value there (`main`'s save keeps a default
    only at a path the person wrote); otherwise the key goes too."""
    files = Files(home)
    held = files.store.user().get("fallback_providers", {})
    if not chain and isinstance(held, Mapping):
        files.apply(DropValue(("fallback_providers",)), DropValue(("fallback_model",)), Stamp())
        return
    value: JsonValue = [plain(entry) for entry in chain]
    files.apply(SetTree(("fallback_providers",), value), DropValue(("fallback_model",)))


def plain(value: object) -> JsonValue:
    """A tree read from config as JSON-like data for the writer (a YAML date or other scalar as its text)."""
    if isinstance(value, Mapping):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(v) for v in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def entries(count: int) -> str:
    return f"{count} {'entry' if count == 1 else 'entries'}"


def line(entry: Entry) -> str:
    base = entry.get("base_url")
    return f"{entry.get('model', '?')}  (via {entry.get('provider', '?')}){f'  [{base}]' if base else ''}"


def say_chain(heading: str, chain: Sequence[Entry], say: Say) -> None:
    say(f"  {heading} ({entries(len(chain))}):")
    say("".join(f"    {index}. {line(entry)}\n" for index, entry in enumerate(chain, 1)))


def say_dropped(dropped: Sequence[str], usable: int, say: Say) -> None:
    """The declared entries the chain ignores, by place and reason."""
    lead = "" if usable else "\n"
    say(f"{lead}  {entries(len(dropped))} in config ignored ({len(dropped) + usable} declared, {usable} usable):")
    for description in dropped:
        say(f"    - {description}")
    say("  Each entry must be a mapping with non-empty 'provider' and 'model' keys;")
    say("  a string entry must be a {provider, model} mapping.\n")


def say_empty(found: Read, empty: str, say: Say) -> bool:
    """With no chain: the ignored entries when some were declared, else *empty*; True when there is none."""
    if found.chain:
        return False
    if found.dropped:
        say_dropped(found.dropped, 0, say)
    else:
        say(f"\n{empty}\n")
    return True


def primary(config: Mapping[str, object]) -> str | None:
    """The primary route in one line (`model  (via provider)`), or the bare model a string names."""
    section = config.get("model")
    if isinstance(section, Mapping):
        provider = str(section.get("provider") or "?").strip() or "?"
        model = str(section.get("default") or section.get("model") or "?").strip() or "?"
        return f"{model}  (via {provider})"
    return (section.strip() or None) if isinstance(section, str) else None


def route_entry(section: object) -> dict[str, object] | None:
    """The `{provider, model, base_url?, api_mode?}` a `model` section names (the picker writes `default`)."""
    if not isinstance(section, Mapping):
        return None
    provider = str(section.get("provider") or "").strip()
    model = str(section.get("default") or section.get("model") or "").strip()
    if not provider or not model:
        return None
    entry: dict[str, object] = {"provider": provider, "model": model}
    entry.update({key: value for key in ("base_url", "api_mode") if (value := str(section.get(key) or "").strip())})
    return entry


# -- one deployment ---------------------------------------------------------------------------------------


def _url(value: object) -> str:
    return str(value or "").strip().rstrip("/").lower()


def same_deployment(a: Entry, b: Entry) -> bool:
    """The same model on the same backend. Provider and model must match, and the base URLs when both name
    one; under two labels, the same URL and model are one deployment unless both labels are built-in
    providers (each has its own credential)."""
    pa, pb = str(a.get("provider") or "").strip().lower(), str(b.get("provider") or "").strip().lower()
    ma, mb = str(a.get("model") or "").strip().lower(), str(b.get("model") or "").strip().lower()
    ua, ub = _url(a.get("base_url")), _url(b.get("base_url"))
    if not (pa and pb and pa == pb):
        built_in = catalog().providers.keys() - {"custom"}
        return bool(ua and ua == ub and ma and ma == mb and not (pa in built_in and pb in built_in))
    if not (ma and mb and ma == mb):
        return False
    return not (ua and ub and ua != ub)
