"""Which delegation backend routes a session's children (`delegation.backend`), and each task's route.

`default` is Hermes' own routing (`routing.child_route` on the `delegation` section); any other name is a plugin's
`[[backend]] family = "delegation"` (`hermes_plugin.delegation`). A session routes on the backend its
`delegate_task` schema was built from (`ToolSurface.delegation_backend`, pinned with its tools): the schema is part
of the cached prompt, so a later change of `delegation.backend` applies from the next session. A backend that is
missing, disabled or reports it cannot run fails closed: the call is a tool error naming it and the fix, never a
run on another route (`main`'s 9799efea71).

Per task (`route_tasks`): a parameter the session's backend did not declare refuses that task and names the saved
backend (`main`'s 773691ae2f, 1c6cd5b8ec); a value outside a parameter's `enum` refuses it; the backend's
`RouteRefused` refuses it; its siblings still run. A route resolves through the same resolver as `delegation.*`;
an unknown `reasoning_effort` and a speed tier the route does not offer refuse the task; a `profile` route runs the
child as that profile's home (its config, model, credentials, skills, SOUL.md and terminal policy).
"""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol

from hermes_plugin.delegation import (
    DelegationConfig,
    Route,
    RouteRefused,
    TaskRequest,
)

from hermes.agent.delegation.child import section
from hermes.agent.delegation.routing import ChildRoute, Unroutable, child_route
from hermes.core.config.store import ConfigStore
from hermes.core.home import Home, InvalidProfileName, ProfileId
from hermes.core.json import JsonObject, JsonValue
from hermes.model import parse_reasoning
from hermes.plugins import delegation_rows, open_delegation
from hermes.tools import DelegationSchema

if TYPE_CHECKING:
    from hermes.agent.delegation.child import Family
    from hermes.agent.delegation.tasks import Task
    from hermes.plugins import Plugins

DEFAULT = "default"
_EFFORTS = ("minimal", "low", "medium", "high", "xhigh", "max", "ultra")   # `main`'s VALID_REASONING_EFFORTS


class Strategy(Protocol):
    """A delegation backend as `delegate_task` uses it (Hermes' own, or a plugin's behind the call boundary)."""

    @property
    def name(self) -> str: ...

    def task_parameters(self, config: DelegationConfig) -> Mapping[str, Mapping[str, JsonValue]]: ...

    def description(self, config: DelegationConfig) -> str: ...

    def route_task(self, task: TaskRequest, config: DelegationConfig) -> Route: ...


class Builtin:
    """`default`: every child follows the `delegation` section, else the parent's route."""

    name = DEFAULT

    def task_parameters(self, config: DelegationConfig) -> Mapping[str, Mapping[str, JsonValue]]:
        return {}

    def description(self, config: DelegationConfig) -> str:
        return ""

    def route_task(self, task: TaskRequest, config: DelegationConfig) -> Route:
        raise AssertionError("the default backend routes on the delegation section itself")


def configured(section: Mapping[str, JsonValue]) -> str:
    """`delegation.backend` normalized; blank or not a string means `default`."""
    raw = section.get("backend")
    return raw.strip().lower() if isinstance(raw, str) and raw.strip() else DEFAULT


def settings_of(section: Mapping[str, JsonValue], name: str) -> Mapping[str, JsonValue]:
    backends = section.get("backends")
    own = backends.get(name) if isinstance(backends, Mapping) else None
    return own if isinstance(own, Mapping) else {}


def config_for(section: Mapping[str, JsonValue], name: str) -> DelegationConfig:
    detached = json.loads(json.dumps(section, default=str))
    return DelegationConfig(detached, settings_of(detached, name))


def open_strategy(name: str, plugins: Plugins | None) -> Strategy | str:
    """The backend *name*, or the reason it cannot run (the tool error, with the fix)."""
    if name == DEFAULT:
        return Builtin()
    if plugins is None:
        return (f"Delegation backend '{name}' is not installed: this session runs without plugins. Switch back to "
                f"the default backend (`hermes config set delegation.backend default`).")
    return open_delegation(plugins, name)


def declared(strategy: Strategy, config: DelegationConfig) -> dict[str, JsonObject]:
    """The backend's per-task parameters (checked at the plugin boundary), as detached copies."""
    return {name: json.loads(json.dumps(schema)) for name, schema in strategy.task_parameters(config).items()}


def schema_extension(section: Mapping[str, JsonValue], plugins: Plugins | None) -> DelegationSchema:
    """For a session being built: the configured backend's parameters (none for `default`, or for a backend that
    cannot run, which fails closed when a task is delegated)."""
    name = configured(section)
    strategy = open_strategy(name, plugins)
    if isinstance(strategy, str) or name == DEFAULT:
        return DelegationSchema(name)
    config = config_for(section, name)
    return DelegationSchema(name, declared(strategy, config), strategy.description(config))


@dataclass(frozen=True, slots=True)
class TaskRoute:
    """How one child is built: its resolved route (or the profile it runs as), the label it reports, or why the
    task was refused (`error`: it is not started; its siblings are)."""

    backend: str
    child: ChildRoute | None = None
    profile: Home | None = None
    label: str = ""
    error: str = ""
    request: Mapping[str, JsonValue] = field(default_factory=dict)

    def report(self) -> JsonObject | None:
        """The `route` a backend-routed result carries (None for the default backend's unlabelled route)."""
        if self.backend == DEFAULT and not self.label:
            return None
        return {"backend": self.backend, **({"label": self.label} if self.label else {})}

    def effort(self, parent: str | None) -> str | None:
        """The reasoning level the child is given: its route's, else the parent's setting; None for a profile
        route (the profile's own config decides) and when neither sets one."""
        if self.profile is not None:
            return None
        level = self.child.reasoning if self.child is not None else None
        if level is None:
            return parent or None
        return level.effort if level.enabled else "none"

    def refused_entry(self, index: int) -> JsonObject:
        return {"task_index": index, "status": "error", "summary": None, "error": self.error, "api_calls": 0,
                "duration_seconds": 0, "route": {**(self.report() or {"backend": self.backend}), "refused": True}}


def route_tasks(family: Family, backend: str, tasks: Sequence[Task], plugins: Plugins | None
                ) -> tuple[list[TaskRoute], str | None]:
    """One `TaskRoute` per task from *backend* (the session's), or `([], error)` when it cannot run."""
    whole = section(family.config)
    strategy = open_strategy(backend, plugins)
    if isinstance(strategy, str):
        return [], f"{strategy} No subagent was started."
    if backend == DEFAULT:
        try:
            routed = _resolve(family, whole)
        except Unroutable as refusal:
            return [], str(refusal)
        return [TaskRoute(DEFAULT, routed, error=_undeclared(DEFAULT, task.index, extra, config_for(whole, DEFAULT),
                                                             plugins) if (extra := _extra(task, {})) else "")
                for task in tasks], None
    # A plugin backend reads its settings as config.yaml has them now (main's live `_load_config()`): a command
    # that changed them and rebuilt this session's tools (`--now`) must route on what the schema was rebuilt from.
    whole = section(ConfigStore(family.home.path).load(lookup=family.environ.get, keep_good=True))
    config = config_for(whole, backend)
    params = declared(strategy, config)
    cache: dict[str, TaskRoute] = {}
    routes = []
    for task in tasks:
        request = {name: task.params[name] for name in params if task.params.get(name) is not None}
        try:
            route = _route_one(strategy, params, task, config, plugins)
            routes.append(_task_route(family, backend, route, whole, cache, request))
        except (RouteRefused, Unroutable) as refusal:
            routes.append(TaskRoute(backend, error=str(refusal), request=request))
    return routes, None


def _route_one(strategy: Strategy, params: Mapping[str, Mapping[str, JsonValue]], task: Task, config: DelegationConfig,
               plugins: Plugins | None) -> Route:
    if undeclared := _extra(task, params):
        raise RouteRefused(_undeclared(strategy.name, task.index, undeclared, config, plugins))
    given = {name: task.params[name] for name in params if task.params.get(name) is not None}
    for name, value in given.items():
        enum = params[name].get("enum")
        if isinstance(enum, list) and value not in enum:
            raise RouteRefused(f"Task {task.index}: '{name}' must be one of {', '.join(map(str, enum))} "
                               f"(got {value!r}).")
    request = TaskRequest(task.goal, task.index, task.context or "", given)
    try:
        route = strategy.route_task(request, config)
    except RouteRefused as refusal:
        raise RouteRefused(f"Task {task.index}: {refusal}") from None
    if route.reasoning_effort and not route.profile and parse_reasoning(route.reasoning_effort) is None:
        raise RouteRefused(f"Task {task.index}: unknown reasoning_effort {route.reasoning_effort!r} on this route. "
                           f"Use none or one of: {', '.join(_EFFORTS)}.")
    if route.service_tier and not route.profile:
        word = route.service_tier.strip().lower()
        if word not in ("normal", "fast", "ultrafast"):
            raise RouteRefused(f"Task {task.index}: Unknown service_tier '{route.service_tier}'. Use normal, fast, "
                               "or ultrafast.")
        if word != "normal":
            raise RouteRefused(f"Task {task.index}: service_tier '{word}' is not available for model "
                               f"'{route.model or 'the parent model'}' on provider "
                               f"'{route.provider or 'the parent provider'}'. Omit service_tier or choose a "
                               "model/provider that offers it.")
    if route.request_overrides and not route.profile:
        raise RouteRefused(f"Task {task.index}: request overrides on a delegation route are not available in this "
                           "version of Hermes. Pick another option.")
    if route.api_mode and not route.profile:
        raise RouteRefused(f"Task {task.index}: api_mode on a delegation route is not available in this version of "
                           "Hermes (the endpoint's wire is chosen from its provider). Remove it or pick another "
                           "option.")
    return route


def _extra(task: Task, params: Mapping[str, object]) -> list[str]:
    return sorted(name for name, value in task.params.items() if value is not None and name not in params)


def _undeclared(active: str, index: int, names: list[str], config: DelegationConfig, plugins: Plugins | None) -> str:
    listed = ", ".join(f"'{name}'" for name in names)
    owners = sorted(other for other in _other_backends(active, plugins) if set(names) & set(_params_of(other, plugins,
                                                                                                       config)))
    head = f"Task {index}: the delegation backend is '{active}', which does not take {listed}"
    fix = (f"run `/delegation {active} --now` to rebuild this session's delegate_task for '{active}', "
           f"or start a new session with /new")
    if owners:
        quoted = ", ".join(f"'{owner}'" for owner in owners)
        return (f"{head} (declared by {quoted}), so this task was not started. This session's delegate_task was "
                f"built for another backend: {fix}.")
    return (f"{head}, and no installed delegation backend does, so this task was not started. Resend it without "
            f"{listed}; if this session's delegate_task tool offers {listed}, {fix}.")


def _other_backends(active: str, plugins: Plugins | None) -> list[str]:
    if plugins is None:
        return []
    return [row.name for row in delegation_rows(plugins) if row.name != active]


def _params_of(name: str, plugins: Plugins | None, config: DelegationConfig) -> Mapping[str, JsonValue]:
    strategy = open_strategy(name, plugins)
    if isinstance(strategy, str):
        return {}
    return declared(strategy, DelegationConfig(config.section, settings_of(config.section, name)))


def _task_route(family: Family, backend: str, route: Route, whole: Mapping[str, JsonValue], cache: dict[str, TaskRoute],
                request: Mapping[str, JsonValue]) -> TaskRoute:
    label = route.label
    if route.profile:
        key = json.dumps({"profile": route.profile})
        if key not in cache:
            cache[key] = TaskRoute(backend, profile=_profile_home(family.home, route.profile))
    else:
        fields: JsonObject = {k: v for k, v in (("model", route.model), ("provider", route.provider),
                                                    ("base_url", route.base_url), ("api_key", route.api_key),
                                                    ("reasoning_effort", route.reasoning_effort)) if v}
        chain: JsonValue = (list(route.fallback_providers) if route.fallback_providers is not None
                            else whole.get("fallback_providers"))
        if chain is not None:
            fields["fallback_providers"] = chain
        key = json.dumps(fields, sort_keys=True, default=str)
        if key not in cache:
            cache[key] = TaskRoute(backend, _resolve(family, fields))
    found = cache[key]
    return TaskRoute(backend, found.child, found.profile, label, request=request)


def _resolve(family: Family, fields: Mapping[str, JsonValue]) -> ChildRoute:
    return child_route(fields, family.route, family.config.data, family.environ, family.home, family.providers)


def _profile_home(home: Home, name: str) -> Home:
    try:
        target = Home.of(home.root, ProfileId.parse(name.strip()))
    except InvalidProfileName:
        target = None
    if target is None or not target.path.is_dir():
        raise RouteRefused(f"Profile {name!r} does not exist (see `hermes profile list`).")
    return target
