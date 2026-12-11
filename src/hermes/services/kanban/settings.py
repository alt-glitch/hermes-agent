"""The `kanban` section of a profile's `config.yaml`, parsed once into what each kanban verb and the dispatcher
need: the breaker's failure limit, the diagnostics thresholds, the claim allowlist (`dispatch_profiles`).

`main` reads these keys from the effective config (defaults merged) except `dispatch_profiles`, which it
reads from the user's own file: the defaults hold a `None` placeholder that would fake the key's presence
and turn the allowlist fail-closed (`hermes_cli/kanban_db_dispatch.py` `_dispatch_profile_allowlist`).
"""

from collections.abc import Mapping
from pathlib import Path
from typing import Final

from hermes.core.json import JsonValue
from hermes.services.kanban import diagnostics as kd

type Tree = Mapping[str, JsonValue]

DEFAULT_FAILURE_LIMIT: Final = 2
FAIL_CLOSED: Final = (
    "none (fail-closed: kanban.dispatch_profiles is present but names no valid profile, or the config could not "
    "be read — omit the key to allow any)"
)


def _store(home: Path):
    from hermes.core.config.store import ConfigStore

    return ConfigStore.file(home / "config.yaml")


def effective(home: Path | None, environ: Mapping[str, str]) -> Tree | None:
    """The profile's effective config tree, or None without a home or a readable file."""
    if home is None:
        return None
    try:
        return _store(home).load(lookup=environ.get).data
    except Exception:  # an unreadable config reads as `main`'s empty one: the verb still answers
        return None


def user(home: Path | None, environ: Mapping[str, str]) -> Tree | None:
    """The user's own file, unmerged (None: no home, or unreadable)."""
    if home is None:
        return None
    try:
        return _store(home).load(lookup=environ.get).user
    except Exception:  # unreadable: the allowlist fails closed
        return None


def _object(value: JsonValue) -> Tree:
    return value if isinstance(value, dict) else {}


def _whole(value: JsonValue, default: int) -> int:
    """A positive whole number (`main`'s `_positive_int`): anything else is the default."""
    try:
        parsed = int(value) if isinstance(value, int | float | str) and not isinstance(value, bool) else default
    except ValueError:
        return default
    return parsed if parsed >= 1 else default


def _number(value: JsonValue, default: float) -> float:
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) else default


def failure_limit(tree: Tree | None) -> int:
    """`kanban.failure_limit` (2 when unset or not a positive whole number)."""
    return _whole(_object(tree.get("kanban")).get("failure_limit"), DEFAULT_FAILURE_LIMIT) if tree else 2


def diagnostics(tree: Tree | None) -> kd.Settings:
    """`main`'s `config_from_runtime_config`: the breaker's `kanban.failure_limit` is the threshold unless
    `kanban.diagnostics` names one, and the triage rule learns whether its auxiliary slots or a main model
    are set."""
    if tree is None:
        return kd.DEFAULTS
    kanban = _object(tree.get("kanban"))
    own = _object(kanban.get("diagnostics"))
    limit = _whole(kanban.get("failure_limit"), DEFAULT_FAILURE_LIMIT)
    explicit = own.get("failure_threshold", own.get("spawn_failure_threshold"))
    auxiliary = _object(tree.get("auxiliary"))
    triage = kd.Triage(
        auto_decompose=bool(kanban.get("auto_decompose", True)),
        decomposer_explicit=_slot_set(auxiliary.get("kanban_decomposer")),
        specifier_explicit=_slot_set(auxiliary.get("triage_specifier")),
        main_model_visible=_model_visible(tree.get("model")),
    )
    return kd.Settings(
        failure_threshold=_whole(explicit, limit) if explicit is not None else limit,
        failure_limit=_whole(own.get("failure_limit"), limit),
        crash_threshold=_whole(own.get("crash_threshold"), 2),
        blocked_stale_hours=_number(own.get("blocked_stale_hours"), 24.0),
        block_cycle_threshold=_whole(own.get("block_cycle_threshold"), 3),
        block_cycle_window_seconds=_number(own.get("block_cycle_window_seconds"), 86400.0),
        stranded_threshold_seconds=_number(own.get("stranded_threshold_seconds"), 1800.0),
        stale_running_grace_seconds=_number(own.get("stale_running_grace_seconds"), 3600.0),
        triage=triage,
    )


def _slot_set(slot: JsonValue) -> bool:
    """An auxiliary slot a person configured: a provider other than `auto`, or a model, URL or key."""
    if not isinstance(slot, dict):
        return False
    provider = str(slot.get("provider") or "").strip().lower()
    return bool(provider and provider != "auto") or any(
        str(slot.get(k) or "").strip() for k in ("model", "base_url", "api_key")
    )


def _model_visible(model: JsonValue) -> bool:
    if isinstance(model, dict):
        provider = str(model.get("provider") or "").strip()
        name = str(model.get("default") or model.get("model") or model.get("name") or "").strip()
        return bool(provider and name)
    return bool(str(model or "").strip())


def allowlist(own: Tree | None) -> frozenset[str] | None:
    """The profiles this home may claim for (`kanban.dispatch_profiles`): None when the key is absent (any);
    a present value is fail-closed (empty, null, an unreadable file: nothing)."""
    if own is None:
        return frozenset()
    kanban = own.get("kanban")
    if kanban is not None and not isinstance(kanban, dict):
        return frozenset()
    if not isinstance(kanban, dict) or "dispatch_profiles" not in kanban:
        return None
    raw = kanban["dispatch_profiles"]
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return frozenset()
    names = [str(n) for n in raw] if isinstance(raw, list) else str(raw).split(",")
    return frozenset(n.strip().lower() for n in names if n.strip())


def allowlist_summary(own: Tree | None) -> str:
    """`kanban diagnostics`' first line: `any`, the sorted names, or the fail-closed explanation."""
    allowed = allowlist(own)
    if allowed is None:
        return "any"
    return ", ".join(sorted(allowed)) if allowed else FAIL_CLOSED


__all__ = ["Tree", "allowlist", "allowlist_summary", "diagnostics", "effective", "failure_limit", "user"]
