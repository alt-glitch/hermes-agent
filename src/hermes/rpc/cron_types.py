"""Run history and operator cancellation for scheduled jobs."""
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from hermes.rpc.types import CronJobId, ModelChoice, SessionId


@dataclass(frozen=True, slots=True, kw_only=True)
class CronRuns:
    id: CronJobId
    limit: int = 20


@dataclass(frozen=True, slots=True, kw_only=True)
class CronAttempt:
    id: CronJobId
    execution: str | None
    session: SessionId | None
    status: Literal["claimed", "running", "completed", "failed", "cancelled", "missed", "unknown"]
    started_at: float
    finished_at: float | None
    error: str | None
    delivery: str | None
    stopping: bool
    preview: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class CronHistory:
    runs: tuple[CronAttempt, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class CancelCron:
    id: CronJobId
    execution: str


@dataclass(frozen=True, slots=True, kw_only=True)
class CronCancellation:
    requested: bool
    execution: str


@dataclass(frozen=True, slots=True, kw_only=True)
class CronOptions:
    id: CronJobId
    model: ModelChoice | None
    catch_up: bool | None
    script: str | None = None
    script_only: bool = False
    last_error: str | None = None
    cancelled: bool = False
    completed: bool = False
    spent: bool = False
    delivery_error: bool = False
    revision: str = ""
    run_limit: int | None = None
    remember: bool = False
    queued_at: float | None = None
    last_run_silent: bool | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class CronRemoval:
    """Hold the revision the operator saw. Undo and commit target that exact hold."""
    id: CronJobId
    action: Literal["hold", "undo", "commit"]
    revision: str
    token: str


@dataclass(frozen=True, slots=True, kw_only=True)
class CronRemovalState:
    status: Literal["held", "restored", "removed"]
    remaining_ms: int = 0


@dataclass(frozen=True, slots=True, kw_only=True)
class CronTarget:
    """A configured platform or local bot, without addresses or credentials."""
    id: str
    name: str
    home_target_set: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class CronTargets:
    targets: tuple[CronTarget, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class BlueprintField:
    name: str
    label: str
    type: Literal["time", "enum", "weekdays", "text"]
    default: str | None
    options: tuple[str, ...]
    optional: bool
    strict: bool
    help: str


@dataclass(frozen=True, slots=True, kw_only=True)
class BlueprintDraft:
    prompt: str
    schedule: str
    deliver: str
    skills: tuple[str, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class AutomationBlueprint:
    key: str
    title: str
    description: str
    category: str
    tags: tuple[str, ...]
    plugin: str | None
    fields: tuple[BlueprintField, ...]
    prefill: BlueprintDraft | None


@dataclass(frozen=True, slots=True, kw_only=True)
class CronBlueprints:
    blueprints: tuple[AutomationBlueprint, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class ScheduleBlueprint:
    key: str
    values: Mapping[str, str]
