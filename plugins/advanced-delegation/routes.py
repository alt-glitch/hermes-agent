"""The two delegation backends: `model_map` (the agent picks a named model route per subagent) and
`profile_routes` (the agent runs a subagent as one of the user's Hermes profiles).

Settings live where the previous plugin kept them, `delegation.backends.<name>` of config.yaml::

    delegation:
      backend: model_map
      backends:
        model_map:
          options:
            - {name: fast, description: Cheap and quick., provider: openrouter, model: google/gemini-3-flash-preview}
            - {name: deep, description: Slow and careful., provider: anthropic, model: claude-opus-5,
               reasoning_effort: high}
          default: fast
        profile_routes:
          profiles:
            - {name: coder, description: Writes and refactors code; runs tests.}
          default: coder

`delegate_task` gains a per-task `option` (or `profile`) enum of those names. A task without one runs on the
mode's `default` when set, else on the parent's own route; in these modes `delegation.model` /
`delegation.provider` are inactive. The raw provider, model, endpoint and key never become model-facing.
"""

import logging
from collections.abc import Mapping
from typing import Any

from hermes_plugin import Plugin
from hermes_plugin.delegation import DelegationBackend, DelegationConfig, Route, RouteRefused, TaskRequest

log = logging.getLogger(__name__)

ROUTE_FIELDS = ("provider", "model", "base_url", "api_key", "api_mode", "reasoning_effort", "service_tier")
DAYBREAK = "daybreak"


class Once:
    """Each settings problem is logged once per backend object (`task_parameters` and `route_task` run on every
    session build and every task)."""

    def __init__(self) -> None:
        self.said: set[str] = set()

    def warn(self, text: str) -> None:
        if text not in self.said:
            self.said.add(text)
            log.warning("%s", text)


def text(value: Any) -> str:
    return " ".join(value.split()) if isinstance(value, str) else ""


def entry_problem(entry: Any) -> str:
    if not isinstance(entry, Mapping):
        return "is not a mapping"
    if not text(entry.get("name")) or not text(entry.get("description")):
        return "needs a name and a description"
    if not text(entry.get("model")):
        return "needs a model"
    if not (text(entry.get("provider")) or text(entry.get("base_url"))):
        return "needs a provider or a base_url"
    daybreak = entry.get(DAYBREAK)
    if daybreak not in (None, True, False):
        return f"has {DAYBREAK}: {daybreak!r}; use true or false"
    if daybreak is True and text(entry.get("provider")).lower() != "openai-codex":
        return f"sets {DAYBREAK}: true, which needs provider: openai-codex"
    return ""


def configured_options(settings: Mapping[str, Any], once: Once | None = None) -> dict[str, dict[str, Any]]:
    """`{name: {description, route, daybreak}}` from `options` in config order, skipping malformed entries and
    repeated names."""
    path = "delegation.backends.model_map"
    once = once or Once()
    raw = settings.get("options")
    if raw is None:
        return {}
    if not isinstance(raw, list):
        once.warn(f"{path}.options must be a list of {{name, description, provider/base_url, model}} entries; "
                  "ignoring it.")
        return {}
    options: dict[str, dict[str, Any]] = {}
    for i, entry in enumerate(raw):
        if problem := entry_problem(entry):
            once.warn(f"{path}.options[{i}] {problem}; skipped.")
            continue
        name = text(entry["name"])
        if name in options:
            once.warn(f"{path}.options[{i}] repeats option {name!r}; skipped.")
            continue
        route = {key: entry[key].strip() for key in ROUTE_FIELDS
                 if isinstance(entry.get(key), str) and entry[key].strip()}
        if isinstance(entry.get("fallback_providers"), list):
            route["fallback_providers"] = list(entry["fallback_providers"])
        options[name] = {"description": text(entry["description"]), "route": route,
                         "daybreak": entry.get(DAYBREAK) is True}
    return options


def configured_profiles(settings: Mapping[str, Any], once: Once | None = None) -> list[tuple[str, str]]:
    """`[(name, description), ...]` from `profiles` in config order, skipping entries without a name and
    repeated names."""
    path = "delegation.backends.profile_routes"
    once = once or Once()
    raw = settings.get("profiles")
    if raw is None:
        return []
    if not isinstance(raw, list):
        once.warn(f"{path}.profiles must be a list of {{name, description}} entries; ignoring it.")
        return []
    entries: list[tuple[str, str]] = []
    seen: set[str] = set()
    for i, entry in enumerate(raw):
        name = entry.get("name") if isinstance(entry, Mapping) else None
        if not isinstance(name, str) or not name.strip():
            once.warn(f"{path}.profiles[{i}] has no name; skipped.")
            continue
        name = name.strip()
        if name in seen:
            once.warn(f"{path}.profiles[{i}] repeats profile {name!r}; skipped.")
            continue
        seen.add(name)
        entries.append((name, text(entry.get("description"))))
    return entries


class ModelMap(DelegationBackend):
    """`delegation.backend: model_map`."""

    def __init__(self) -> None:
        self.once = Once()

    def task_parameters(self, config: DelegationConfig) -> Mapping[str, Mapping[str, Any]]:
        options = configured_options(config.settings, self.once)
        if not options:
            return {}
        lines = ["Which configured model runs this subagent. Omit for the default subagent route.",
                 *(f"{name}: {option['description']}" for name, option in options.items())]
        return {"option": {"type": "string", "enum": list(options), "description": "\n".join(lines)}}

    def description(self, config: DelegationConfig) -> str:
        if not configured_options(config.settings, self.once):
            return ""
        return "Each task may set `option` to run that subagent on one of the listed models."

    def route_task(self, task: TaskRequest, config: DelegationConfig) -> Route:
        options = configured_options(config.settings, self.once)
        chosen = task.params.get("option")
        if not chosen:
            default = config.settings.get("default")
            chosen = default.strip() if isinstance(default, str) else ""
            if chosen and chosen not in options:
                self.once.warn(f"delegation.backends.model_map.default {chosen!r} is not an option in "
                               "delegation.backends.model_map.options; tasks without an option use the default "
                               "route.")
                chosen = ""
        if not chosen:
            return Route()
        if chosen not in options:
            # The enum is pinned when the session is built but settings are live: an edit can remove an option a
            # task still names. The task runs on the default route instead of failing.
            self.once.warn(f"delegation.backends.model_map.options has no {chosen!r} any more; this task uses the "
                           "default route.")
            return Route()
        option = options[str(chosen)]
        if option["daybreak"]:
            raise RouteRefused(f"Option {chosen!r} uses Daybreak, which is not available in this version of "
                               "Hermes. Pick another option.")
        route = option["route"]
        return Route(model=route.get("model", ""), provider=route.get("provider", ""),
                     base_url=route.get("base_url", ""), api_key=route.get("api_key", ""),
                     api_mode=route.get("api_mode", ""), reasoning_effort=route.get("reasoning_effort", ""),
                     service_tier=route.get("service_tier", ""), fallback_providers=route.get("fallback_providers"),
                     label=str(chosen))


class ProfileRoutes(DelegationBackend):
    """`delegation.backend: profile_routes`."""

    def __init__(self) -> None:
        self.once = Once()

    def task_parameters(self, config: DelegationConfig) -> Mapping[str, Mapping[str, Any]]:
        profiles = configured_profiles(config.settings, self.once)
        if not profiles:
            return {}
        lines = ["Run this subagent as one of these Hermes profiles: it then uses that profile's own model, "
                 "skills, persona and credentials. Omit for the default subagent route.",
                 *(f"{name}: {description}" if description else name for name, description in profiles)]
        return {"profile": {"type": "string", "enum": [name for name, _ in profiles],
                            "description": "\n".join(lines)}}

    def description(self, config: DelegationConfig) -> str:
        if not configured_profiles(config.settings, self.once):
            return ""
        return "Each task may set `profile` to run that subagent as one of the listed Hermes profiles."

    def route_task(self, task: TaskRequest, config: DelegationConfig) -> Route:
        chosen = task.params.get("profile")
        if chosen:  # Hermes already refused anything outside the enum
            return Route(profile=str(chosen), label=str(chosen))
        default = config.settings.get("default")
        if isinstance(default, str) and default.strip():
            default = default.strip()
            if default in {name for name, _ in configured_profiles(config.settings, self.once)}:
                return Route(profile=default, label=default)
            self.once.warn(f"delegation.backends.profile_routes.default {default!r} is not in "
                           "delegation.backends.profile_routes.profiles; tasks without a profile use the default "
                           "route.")
        return Route()


def model_map(plugin: Plugin) -> ModelMap:
    return ModelMap()


def profile_routes(plugin: Plugin) -> ProfileRoutes:
    return ProfileRoutes()
