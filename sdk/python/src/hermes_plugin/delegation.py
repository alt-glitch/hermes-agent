"""(API 1.6) Delegation backends: how one `delegate_task` task becomes a child run.

A plugin declares one per mode in its manifest, chosen by `delegation.backend` in config.yaml (unset or
`default`: Hermes' own routing on the `delegation` section)::

    [[backend]]
    family = "delegation"
    name = "model_map"
    label = "Model routes"
    summary = "The agent picks a named model route for each subagent."
    route_keys = ["daybreak"]
    factory = "routes:model_map"

`factory(plugin)` returns a `DelegationBackend`. Hermes keeps the whole lifecycle (spawn, isolation, depth,
concurrency, background units, stop, results, `output_schema`, progress); a backend only answers which route a
task takes, and may add per-task parameters to the `delegate_task` schema. Everything crossing this interface is
plain data, so a backend could later run in another process unchanged.

A session routes on the backend its `delegate_task` schema was built from: the schema is part of the cached
prompt, so a changed `delegation.backend` applies from the next session (or from the next turn when a command
asks for it with `plugin.backends.select(..., apply_now=True)`). A backend that is missing, disabled or reports
it cannot run fails closed: the call is a tool error naming the backend and the fix, never a run on another route.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

type JsonValue = bool | int | float | str | list[JsonValue] | dict[str, JsonValue] | None

RESERVED_TASK_PARAMETERS = frozenset({
    "goal", "context", "index", "output_schema", "images", "group", "role", "toolsets",
    "acp_command", "acp_args", "provider", "model", "base_url", "api_key", "api_mode",
})
"""Per-task property names Hermes owns: a backend adds parameters, it never redefines these, and the raw route
fields never become model-facing."""

PARAMETER_NAME = r"[a-z][a-z0-9_]{0,63}"
"""What a task parameter's name must match."""

SERVICE_TIERS = ("normal", "fast", "ultrafast")


class RouteRefused(Exception):
    """Raised by `route_task` to refuse one task. The message is the tool error the model reads (its siblings
    still run), so phrase it as an instruction."""


@dataclass(frozen=True, slots=True)
class Route:
    """Where one child runs. Every field empty: the child runs where an empty `delegation` section would put it
    (the parent's route). The route fields mean what the matching `delegation.*` keys mean and are resolved by the
    same resolver. `profile` names a Hermes profile: the child then runs as that profile (its config, model,
    credentials, skills, SOUL.md and terminal policy) and the other route fields are ignored. `fallback_providers`
    None takes `delegation.fallback_providers`; `[]` turns fallback off. `service_tier` is one of
    `SERVICE_TIERS`, refused when the resolved route does not offer it. `label` is shown with the child's progress
    and result (an option's name)."""

    model: str = ""
    provider: str = ""
    base_url: str = ""
    api_key: str = field(default="", repr=False)
    api_mode: str = ""
    request_overrides: Mapping[str, JsonValue] = field(default_factory=dict)
    reasoning_effort: str = ""
    service_tier: str = ""
    fallback_providers: Sequence[JsonValue] | None = None
    profile: str = ""
    label: str = ""


@dataclass(frozen=True, slots=True)
class DelegationConfig:
    """What a backend reads, read-only: `section` is the profile's whole `delegation` section, `settings` this
    backend's own block `delegation.backends.<name>` (empty when unset)."""

    section: Mapping[str, JsonValue]
    settings: Mapping[str, JsonValue]


@dataclass(frozen=True, slots=True)
class TaskRequest:
    """One task as the backend sees it: its goal, context and position, and the values the model gave for the
    backend's own task parameters (absent when omitted; already checked against each parameter's `enum`)."""

    goal: str
    index: int
    context: str = ""
    params: Mapping[str, JsonValue] = field(default_factory=dict)


class DelegationBackend:
    """Override `route_task`; the schema hooks default to adding nothing.

    `task_parameters` and `description` are called when a session's tools are built, never mid-conversation, and
    must give the same answer for the same config (the schema is part of the cached prompt)."""

    def task_parameters(self, config: DelegationConfig) -> Mapping[str, Mapping[str, JsonValue]]:
        """Extra per-task JSON Schema properties, `{name: schema}`, merged into `delegate_task`'s
        `tasks.items.properties`. Names must match `PARAMETER_NAME` and not be in `RESERVED_TASK_PARAMETERS`. An
        `enum` is enforced by Hermes before `route_task`; a task carrying a parameter not declared here is refused
        before it reaches the backend."""
        return {}

    def description(self, config: DelegationConfig) -> str:
        """Guidance appended to the `delegate_task` description ("" adds nothing)."""
        return ""

    def route_task(self, task: TaskRequest, config: DelegationConfig) -> Route:
        """The route for one task. Raise `RouteRefused` to refuse it."""
        raise NotImplementedError


__all__ = [
    "PARAMETER_NAME", "RESERVED_TASK_PARAMETERS", "SERVICE_TIERS", "DelegationBackend", "DelegationConfig",
    "JsonValue", "Route", "RouteRefused", "TaskRequest",
]
