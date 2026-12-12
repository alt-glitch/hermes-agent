"""Run history and operator cancellation for scheduled jobs."""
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


@dataclass(frozen=True, slots=True, kw_only=True)
class CronTarget:
    """A configured platform or local bot, without addresses or credentials."""
    id: str
    name: str
    home_target_set: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class CronTargets:
    targets: tuple[CronTarget, ...]
