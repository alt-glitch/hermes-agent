"""The delegation settings this plugin owns, for `hermes delegation config`, `/delegation` and the presets.

Reads come from `plugin.backends` (`section("delegation")`, `config(name)`); writes go through it too: its own
blocks `delegation.backends.model_map` / `.profile_routes` with `update_config`, and `delegation.backend` with
`select`, each one locked, comment-preserving transaction that a package-manager-managed install refuses.
"""

import re
from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from typing import Any

from hermes_plugin import CommandCall, Plugin, PluginError

MODES: dict[str, str] = {"default": "Default", "model_map": "Model routes", "profile_routes": "Profile routes"}
MODE_BLURBS: dict[str, str] = {
    "default": "every subagent uses delegation.model / delegation.provider (else your main model)",
    "model_map": "the agent picks a named model route for each subagent",
    "profile_routes": "the agent runs a subagent as one of your Hermes profiles",
}
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
ROUTE_KEYS = ("name", "description", "provider", "base_url", "model", "reasoning_effort", "service_tier", "daybreak")
STRING_ROUTE_KEYS = tuple(key for key in ROUTE_KEYS if key != "daybreak")
EFFORTS = ("minimal", "low", "medium", "high", "xhigh", "max", "ultra")
TIERS = ("normal", "fast", "ultrafast")


def text(value: Any) -> str:
    return " ".join(value.split()) if isinstance(value, str) else ""


def section(plugin: Plugin) -> Mapping[str, Any]:
    """The profile's `delegation` section as config.yaml has it now (read-only)."""
    return plugin.backends.section("delegation")


def current_mode(view: Mapping[str, Any]) -> str:
    raw = view.get("backend")
    return raw.strip().lower() if isinstance(raw, str) and raw.strip() else "default"


def block(view: Mapping[str, Any], mode: str) -> Mapping[str, Any]:
    backends = view.get("backends")
    found = backends.get(mode) if isinstance(backends, Mapping) else None
    return found if isinstance(found, Mapping) else {}


def entries(found: Mapping[str, Any], key: str) -> list[dict[str, Any]]:
    raw = found.get(key)
    return [dict(e) for e in raw if isinstance(e, Mapping)] if isinstance(raw, list) else []


def routes(view: Mapping[str, Any]) -> list[dict[str, Any]]:
    return entries(block(view, "model_map"), "options")


def route_default(view: Mapping[str, Any]) -> str:
    return text(block(view, "model_map").get("default"))


def listed_profiles(view: Mapping[str, Any]) -> list[dict[str, Any]]:
    return entries(block(view, "profile_routes"), "profiles")


def profile_default(view: Mapping[str, Any]) -> str:
    return text(block(view, "profile_routes").get("default"))


# --- writes -----------------------------------------------------------------------------------

def write(plugin: Plugin, mode: str, change: Callable[[dict[str, Any]], None]) -> None:
    """Edit backend *mode*'s own block in one transaction. Raises `PluginError` with the reason (a managed
    install, an unreadable config)."""
    plugin.backends.update_config(mode, change)


def set_mode(plugin: Plugin, mode: str, *, now: CommandCall | None = None) -> None:
    """Save *mode* as `delegation.backend`; *now* (the command being run) also rebuilds that conversation's
    tools at its next turn."""
    if mode not in MODES:
        raise PluginError(f"Unknown delegation mode {mode!r}; use one of: {', '.join(MODES)}.")
    plugin.backends.select("delegation", mode, now=now)


def save_list(plugin: Plugin, mode: str, key: str, items: list[dict[str, Any]], default: str) -> None:
    def change(found: dict[str, Any]) -> None:
        found[key] = items
        if default or "default" in found:
            found["default"] = default  # blank, never removed: main's writer refused to drop a key
    write(plugin, mode, change)


def save_routes(plugin: Plugin, options: list[dict[str, Any]], default: str = "") -> None:
    save_list(plugin, "model_map", "options", options, default)


def save_profiles(plugin: Plugin, items: list[dict[str, Any]], default: str = "") -> None:
    save_list(plugin, "profile_routes", "profiles", items, default)


# --- validation -------------------------------------------------------------------------------

def tier_problem(route: Mapping[str, Any]) -> str:
    """This Hermes offers no speed tiers on any route, so a route asking for one is refused at every spawn."""
    word = text(route.get("service_tier")).lower()
    if not word or word == "normal":
        return ""
    if word not in TIERS:
        return f"Unknown speed tier {word!r}; use normal, fast or ultrafast."
    return (f"Speed tier {word!r} is not offered for {route.get('model')} on "
            f"{route.get('provider') or route.get('base_url')}; every spawn on this route would be refused.")


def daybreak_problem(route: Mapping[str, Any], *, runtime: bool) -> str:
    daybreak = route.get("daybreak")
    if daybreak not in (None, True, False):
        return f"daybreak must be true or false, not {daybreak!r}."
    if daybreak is True and runtime:
        return "Daybreak is not available in this version of Hermes; turn it off for this route."
    return ""


def validate_route(plugin: Plugin, route: Mapping[str, Any], others: Sequence[Mapping[str, Any]], *,
                   runtime: bool = True) -> list[str]:
    """What would make Hermes skip or refuse this route (empty: savable). *others* are the other routes, for the
    unique-name check. *runtime* adds the checks that depend on this machine (provider known, tiers, Daybreak)."""
    problems: list[str] = []
    name = text(route.get("name"))
    if not NAME.fullmatch(name):
        problems.append("A route needs a short name (letters, digits, '.', '_' or '-'; no spaces): "
                        "it is the value the agent picks.")
    elif name in {text(o.get("name")) for o in others}:
        problems.append(f"Another route is already named {name!r}.")
    if not text(route.get("description")):
        problems.append("A route needs a one-line description: it is what the agent reads to choose.")
    if not text(route.get("model")):
        problems.append("A route needs a model.")
    provider = text(route.get("provider"))
    if not provider and not text(route.get("base_url")):
        problems.append("A route needs a provider or a base_url.")
    elif runtime and provider and not plugin.models.known(provider):
        problems.append(f"Unknown provider {provider!r} (see `hermes model` for the providers Hermes knows).")
    effort = route.get("reasoning_effort")
    if effort not in (None, "") and text(effort).lower() not in ("none", *EFFORTS):
        problems.append(f"Unknown reasoning effort {effort!r}; use none or one of: {', '.join(EFFORTS)}.")
    if not problems and (tier := tier_problem(route) if runtime else (
            f"Unknown speed tier {route.get('service_tier')!r}."
            if text(route.get("service_tier")).lower() not in ("", *TIERS) else "")):
        problems.append(tier)
    if not problems and (daybreak := daybreak_problem(route, runtime=runtime)):
        problems.append(daybreak)
    return problems


# --- named model-route presets ----------------------------------------------------------------
# Lists, so a rename or delete never drops a mapping path. Snapshots keep whole entries (api_key, api_mode,
# fallback_providers and later route fields survive a round trip): redact before showing one.

def preset_name(name: Any) -> str:
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise PluginError("A preset name needs 1-64 letters, digits, '.', '_' or '-' (start with a letter or digit).")
    return name


def model_map_block(view: Mapping[str, Any]) -> Mapping[str, Any]:
    backends = view.get("backends", {})
    if not isinstance(backends, Mapping):
        raise PluginError("delegation.backends must be a mapping.")
    found = backends.get("model_map", {})
    if not isinstance(found, Mapping):
        raise PluginError("delegation.backends.model_map must be a mapping.")
    return found


def snapshot(plugin: Plugin, found: Mapping[str, Any], *, runtime: bool = False) -> dict[str, Any]:
    options, default = found.get("options"), found.get("default", "")
    if not isinstance(options, list):
        raise PluginError("Preset options must be a list.")
    if not isinstance(default, str):
        raise PluginError("Preset default must be a route name or an empty string.")
    seen: list[Mapping[str, Any]] = []
    for entry in options:
        if not isinstance(entry, Mapping):
            raise PluginError("Each preset option must be a mapping.")
        for key in (*STRING_ROUTE_KEYS, "api_key", "api_mode"):
            if key in entry and entry[key] is not None and not isinstance(entry[key], str):
                raise PluginError(f"Route field {key} must be a string.")
        if not isinstance(entry.get("name"), str) or not NAME.fullmatch(entry["name"]):
            raise PluginError("Invalid route name in preset.")
        if problems := validate_route(plugin, entry, seen, runtime=runtime):
            raise PluginError(" ".join(problems))
        if "fallback_providers" in entry:
            chain = entry["fallback_providers"]
            if not isinstance(chain, list) or any(not isinstance(item, Mapping) for item in chain):
                raise PluginError("fallback_providers must be a list of mappings.")
            for item in chain:
                if any(value is not None and not isinstance(value, str)
                       for key, value in item.items() if key in (*STRING_ROUTE_KEYS, "api_key", "api_mode")):
                    raise PluginError("Fallback route fields must be strings.")
                fallback = {**entry, **item, "name": "fallback", "description": "Fallback route"}
                if problems := validate_route(plugin, fallback, [], runtime=runtime):
                    raise PluginError(" ".join(problems))
        seen.append(entry)
    if default and default not in {entry["name"] for entry in options}:
        raise PluginError(f"Preset default {default!r} is not an option.")
    return deepcopy({"options": options, "default": default})


def presets(plugin: Plugin, view: Mapping[str, Any]) -> list[dict[str, Any]]:
    raw = model_map_block(view).get("presets", [])
    if not isinstance(raw, list):
        raise PluginError("Model-route presets must be a list.")
    result: list[dict[str, Any]] = []
    names: set[str] = set()
    for entry in raw:
        if not isinstance(entry, Mapping):
            raise PluginError("Each preset must be a mapping.")
        name = preset_name(entry.get("name"))
        if name in names:
            raise PluginError(f"Duplicate preset {name!r}.")
        names.add(name)
        result.append({"name": name, **snapshot(plugin, entry)})
    return result


def list_presets(plugin: Plugin, view: Mapping[str, Any]) -> list[str]:
    return [entry["name"] for entry in presets(plugin, view)]


def get_preset(plugin: Plugin, view: Mapping[str, Any], name: str) -> dict[str, Any]:
    """An isolated `{options, default}` snapshot (credentials included: redact before display)."""
    preset_name(name)
    for entry in presets(plugin, view):
        if entry["name"] == name:
            return {"options": entry["options"], "default": entry["default"]}
    raise PluginError(f"Unknown model-route preset {name!r}.")


def active_preset(plugin: Plugin, view: Mapping[str, Any]) -> str:
    """The saved or used preset's name while the backend and the whole snapshot still match it, else ""."""
    if current_mode(view) != "model_map":
        return ""
    try:
        found = model_map_block(view)
        name = found.get("active_preset", "")
        return name if name and get_preset(plugin, view, name) == snapshot(plugin, found) else ""
    except (PluginError, TypeError):
        return ""


def as_view(found: Mapping[str, Any], mode: str = "model_map") -> dict[str, Any]:
    """A `delegation` section holding *found* as backend *mode*'s block (what the readers above take)."""
    return {"backends": {mode: found}}


def save_preset(plugin: Plugin, name: str, *, overwrite: bool = False) -> None:
    """Snapshot the live model routes without changing the backend; a name collision needs *overwrite*."""
    preset_name(name)
    view = section(plugin)
    taken = snapshot(plugin, model_map_block(view))
    marker = model_map_block(view).get("active_preset", "")
    mode = current_mode(view)

    def change(found: dict[str, Any]) -> None:
        snapshot(plugin, taken, runtime=True)
        saved = presets(plugin, as_view(found))
        if name in [entry["name"] for entry in saved] and not overwrite:
            raise PluginError(f"Preset {name!r} already exists; use overwrite=True to replace it.")
        replacement = {"name": name, **taken}
        saved = [replacement if entry["name"] == name else entry for entry in saved]
        if name not in [entry["name"] for entry in saved]:
            saved.append(replacement)
        found["presets"] = deepcopy(saved)
        if found.get("active_preset", "") == marker:
            found["active_preset"] = name if mode == "model_map" else ""
    write(plugin, "model_map", change)


def use_preset(plugin: Plugin, name: str, *, now: CommandCall | None = None) -> None:
    """Restore only options/default from the named snapshot, then select `model_map`."""
    preset_name(name)

    def change(found: dict[str, Any]) -> None:
        restored = snapshot(plugin, get_preset(plugin, as_view(found), name), runtime=True)
        found.update(deepcopy(restored))
        found["active_preset"] = name
    write(plugin, "model_map", change)
    set_mode(plugin, "model_map", now=now)


def rename_preset(plugin: Plugin, old: str, new: str) -> None:
    preset_name(old)
    preset_name(new)
    if old == new:
        get_preset(plugin, section(plugin), old)
        return

    def change(found: dict[str, Any]) -> None:
        saved = presets(plugin, as_view(found))
        get_preset(plugin, as_view(found), old)
        if new in [entry["name"] for entry in saved]:
            raise PluginError(f"Preset {new!r} already exists.")
        for entry in saved:
            if entry["name"] == old:
                entry["name"] = new
        found["presets"] = deepcopy(saved)
        if found.get("active_preset") == old:
            found["active_preset"] = new
    write(plugin, "model_map", change)


def delete_preset(plugin: Plugin, name: str) -> None:
    preset_name(name)

    def change(found: dict[str, Any]) -> None:
        get_preset(plugin, as_view(found), name)
        found["presets"] = deepcopy([e for e in presets(plugin, as_view(found)) if e["name"] != name])
        if found.get("active_preset") == name:
            found["active_preset"] = ""
    write(plugin, "model_map", change)


# --- display ----------------------------------------------------------------------------------

def route_summary(route: Mapping[str, Any]) -> str:
    """`provider · model [· reasoning X] [· tier]` for one route."""
    where = text(route.get("provider")) or text(route.get("base_url"))
    parts = [where, text(route.get("model"))]
    if text(route.get("reasoning_effort")):
        parts.append(f"reasoning {text(route.get('reasoning_effort'))}")
    if text(route.get("service_tier")) and text(route.get("service_tier")) != "normal":
        parts.append(text(route.get("service_tier")))
    if route.get("daybreak") is True:
        parts.append("daybreak")
    return " · ".join(p for p in parts if p)


def mode_label(mode: str) -> str:
    return MODES.get(mode, mode)


def describe(plugin: Plugin, view: Mapping[str, Any]) -> str:
    """The `--show` text: the mode and what it routes."""
    mode = current_mode(view)
    lines = [f"Delegation mode: {mode_label(mode)} (delegation.backend: {mode})"]
    if mode == "model_map":
        if active := active_preset(plugin, view):
            lines.append(f"  Active preset: {active}")
        options, default = routes(view), route_default(view)
        lines.append(f"  Model routes ({len(options)}){f', default: {default}' if default else ''}:")
        width = max((len(text(o.get('name'))) for o in options), default=0)
        for option in options:
            name = text(option.get("name"))
            mark = "  (default)" if name == default else ""
            lines.append(f"    {name.ljust(width)}  {text(option.get('description'))}")
            lines.append(f"    {''.ljust(width)}  {route_summary(option)}{mark}")
        if not options:
            lines.append("    (none yet: run `hermes delegation config`)")
    elif mode == "profile_routes":
        listed, default = listed_profiles(view), profile_default(view)
        lines.append(f"  Profile routes ({len(listed)}){f', default: {default}' if default else ''}:")
        width = max((len(text(e.get('name'))) for e in listed), default=0)
        for entry in listed:
            name = text(entry.get("name"))
            mark = "  (default)" if name == default else ""
            lines.append(f"    {name.ljust(width)}  {text(entry.get('description'))}{mark}".rstrip())
        if not listed:
            lines.append("    (none yet: run `hermes delegation config`)")
    if mode == "default":
        model = text(view.get("model")) or "your main model"
        provider = text(view.get("provider")) or text(view.get("base_url"))
        lines.append(f"  Subagents use delegation.model: {model}{f' on {provider}' if provider else ''}")
    else:
        lines.append("  Tasks that pick no route run on the mode's default, else the parent's model; "
                     "delegation.model / delegation.provider are inactive in this mode.")
    return "\n".join(lines)
