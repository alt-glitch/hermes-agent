"""Distress signals on a kanban task: the rules `kanban show` prints above the body and `kanban diagnostics`
lists for a whole board, in `main`'s words (`hermes_cli/kanban_diagnostics.py`).

Each rule reads one task's `Facts` (the row, its events and runs in arrival order, its direct parents
and children, the clock, a liveness check for recorded workers) and the `Settings` (the thresholds,
from `kanban.failure_limit` and `kanban.diagnostics.*`); none of them writes anything. A rule that
raises is skipped, as in `main`: a broken rule must not hide the others.
"""

import enum
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final, Literal

from hermes.core.json import JsonObject, JsonValue
from hermes.core.units import Seconds, seconds
from hermes.kanban import settings
from hermes.store.kanban import Task, TaskEvent, TaskRun
from hermes.store.kanban_details import Neighbours


class Severity(enum.StrEnum):
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"

    @property
    def rank(self) -> int:
        return _RANK[self]


_RANK: Final = {Severity.WARNING: 0, Severity.ERROR: 1, Severity.CRITICAL: 2}

type ActionKind = Literal["reclaim", "reassign", "unblock", "cli_hint", "open_docs", "comment"]


@dataclass(frozen=True, slots=True)
class Action:
    """A recovery step a UI offers; `suggested` ones are what the terminal prints."""

    kind: ActionKind
    label: str
    payload: JsonObject = field(default_factory=dict)
    suggested: bool = False

    def as_json(self) -> JsonObject:
        return {"kind": self.kind, "label": self.label, "payload": self.payload, "suggested": self.suggested}


@dataclass(frozen=True, slots=True)
class Diagnostic:
    kind: str
    severity: Severity
    title: str
    detail: str
    actions: tuple[Action, ...]
    first_seen_at: int
    last_seen_at: int
    count: int
    data: JsonObject
    run_id: int | None = None  # None: the whole task

    def as_json(self) -> JsonObject:
        """`main`'s `Diagnostic.to_dict()`, keys in its field order."""
        return {
            "kind": self.kind,
            "severity": self.severity.value,
            "title": self.title,
            "detail": self.detail,
            "actions": [a.as_json() for a in self.actions],
            "first_seen_at": self.first_seen_at,
            "last_seen_at": self.last_seen_at,
            "count": self.count,
            "run_id": self.run_id,
            "data": self.data,
        }


@dataclass(frozen=True, slots=True)
class Triage:
    """What the triage rule needs to know about the auxiliary models (`main`'s `triage_aux_status`)."""

    auto_decompose: bool
    decomposer_explicit: bool
    specifier_explicit: bool
    main_model_visible: bool


@dataclass(frozen=True, slots=True)
class Settings:
    """`main`'s `DEFAULT_CONFIG` merged with `kanban.diagnostics` and `kanban.failure_limit`."""

    failure_threshold: int = 2
    failure_limit: int | None = None  # None: the threshold
    crash_threshold: int = 2
    blocked_stale_hours: float = 24.0
    block_cycle_threshold: int = 3
    block_cycle_window_seconds: float = 24 * 3600.0
    stranded_threshold_seconds: float = 30 * 60.0
    stale_running_grace_seconds: float = 60 * 60.0
    triage: Triage | None = None  # None: no config context (`kanban show`): the triage rule stays silent


@dataclass(frozen=True, slots=True)
class Facts:
    task: Task
    events: Sequence[TaskEvent]  # arrival order
    runs: Sequence[TaskRun]
    now: int
    graph: Neighbours | None = None
    live: Callable[[int, str | None], bool] = lambda pid, fingerprint: False
    fingerprint: str | None = None  # the task row's `worker_started_at`
    host_prefix: str = ""


DEFAULTS: Final = Settings()
HEARTBEAT_MAX_STALE: Final = 60 * 60  # `main`'s DEFAULT_CLAIM_HEARTBEAT_MAX_STALE_SECONDS


def payload(event: TaskEvent) -> Mapping[str, JsonValue]:
    found = event.payload
    return found if isinstance(found, dict) else {}


def _latest(events: Sequence[TaskEvent], kinds: frozenset[str]) -> int:
    return max([0, *(e.created_at for e in events if e.kind in kinds)])


def _hint(label: str, command: str, *, suggested: bool = False) -> Action:
    return Action("cli_hint", label, {"command": command}, suggested)


def _log_hint(task: str) -> Action:
    command = f"hermes kanban log {task}"
    return _hint(f"Check logs: {command}", command, suggested=True)


def _snippet(error: str | None) -> str:
    text = (error or "").strip()
    return text[:500] + ("…" if len(text) > 500 else "") if text else ""


def _recovery(task: Task) -> list[Action]:
    running = task.status == "running"
    out = [Action("reclaim", "Reclaim task")] if running else []
    out.append(Action("reassign", "Reassign to different profile", {"reclaim_first": running}))
    return out


def _newest_first(runs: Sequence[TaskRun]) -> list[TaskRun]:
    return list(reversed(sorted(runs, key=lambda r: r.id)))


def _active(events: Sequence[TaskEvent], kind: str) -> list[TaskEvent]:
    """Events of `kind` with no `completed`/`edited` after them."""
    active: list[TaskEvent] = []
    for event in events:
        if event.kind in ("completed", "edited"):
            active.clear()
        elif event.kind == kind:
            active.append(event)
    return active


def _ids(hits: Sequence[TaskEvent], key: str) -> list[JsonValue]:
    out: list[JsonValue] = []
    for event in hits:
        found = payload(event).get(key)
        for value in found if isinstance(found, list) else []:
            if value not in out:
                out.append(value)
    return out


def _escalate(age: Seconds, threshold: Seconds) -> Severity:
    if age >= threshold * 6:
        return Severity.CRITICAL
    return Severity.ERROR if age >= threshold * 2 else Severity.WARNING


def _age(span: Seconds) -> str:
    return f"{span / 3600:.1f}h" if span >= 3600 else f"{int(span / 60)}m"


def hallucinated_cards(facts: Facts, settings: Settings) -> list[Diagnostic]:
    hits = _active(facts.events, "completion_blocked_hallucination")
    if not hits:
        return []
    actions = [Action("comment", "Add a comment explaining what to do"), *_recovery(facts.task)]
    return [
        Diagnostic(
            "hallucinated_cards",
            Severity.ERROR,
            "Worker claimed cards that don't exist",
            "The completing worker declared created_cards that either didn't exist or weren't created by its "
            "profile. The completion was blocked and the task stayed in its prior state. Usually means the "
            "worker hallucinated ids instead of capturing return values from kanban_create.",
            tuple(actions),
            hits[0].created_at,
            hits[-1].created_at,
            len(hits),
            {"phantom_ids": _ids(hits, "phantom_cards")},
        )
    ]


_TRIAGE_SLOTS: Final = {
    True: (
        "auxiliary.kanban_decomposer",
        "auxiliary.triage_specifier",
        "decomposer",
        "Auto-decompose is on, so the dispatcher needs auxiliary.kanban_decomposer (with "
        "auxiliary.triage_specifier as a fallback for non-fan-out tasks).",
    ),
    False: (
        "auxiliary.triage_specifier",
        "auxiliary.kanban_decomposer",
        "specifier",
        "Auto-decompose is off, so triage tasks need `hermes kanban specify`, which uses auxiliary.triage_specifier.",
    ),
}


def triage_aux_unavailable(facts: Facts, settings: Settings) -> list[Diagnostic]:
    triage, task = settings.triage, facts.task
    if task.status != "triage" or triage is None:
        return []
    auto = triage.auto_decompose
    primary, fallback, what, why = _TRIAGE_SLOTS[auto]
    primary_set, fallback_set = (
        (triage.decomposer_explicit, triage.specifier_explicit)
        if auto
        else (triage.specifier_explicit, triage.decomposer_explicit)
    )
    if primary_set or triage.main_model_visible:
        return []
    name = task.id or "<task_id>"
    actions = [_hint(f"Configure {primary}", f"hermes config set {primary}.provider auto", suggested=True)]
    if not fallback_set:
        actions.append(_hint(f"Or configure fallback {fallback}", f"hermes config set {fallback}.provider auto"))
    if not auto:
        command = f"hermes kanban specify {name}"
        actions.append(_hint(f"Specify manually: {command}", command))
    return [
        Diagnostic(
            "triage_aux_unavailable",
            Severity.WARNING,
            f"Triage {what} has no usable model",
            "This task is still in triage and no working auxiliary model is visible to the dispatcher. "
            f"{why} The default slot uses `provider: auto` which falls back to the main model, but no main "
            "model is configured either. Configure the slot directly or set a main model so the auto fallback "
            "can take over.",
            tuple(actions),
            facts.now,
            facts.now,
            1,
            {"task_id": name, "auto_decompose": auto, "primary_slot": primary, "main_model_visible": False},
        )
    ]


def prose_phantom_refs(facts: Facts, settings: Settings) -> list[Diagnostic]:
    hits = _active(facts.events, "suspected_hallucinated_references")
    if not hits:
        return []
    return [
        Diagnostic(
            "prose_phantom_refs",
            Severity.WARNING,
            "Completion summary references unknown task ids",
            "The completion summary mentions task ids that don't resolve in this board's database. The "
            "completion itself succeeded, but downstream consumers parsing the summary may be pointed at cards "
            "that never existed.",
            tuple(_recovery(facts.task)),
            hits[0].created_at,
            hits[-1].created_at,
            len(hits),
            {"phantom_refs": _ids(hits, "phantom_refs")},
        )
    ]


_OUTCOME_LABELS: Final = {"spawn_failed": "spawn", "timed_out": "timeout", "crashed": "crash"}


def _terminal_trip(events: Sequence[TaskEvent]) -> bool:
    """The newest breaker trip was a provider error no retry fixes, and nothing resumed the task since."""
    for event in reversed(events):
        if event.kind == "gave_up":
            return bool(payload(event).get("terminal_provider"))
        if event.kind in ("unblocked", "promoted", "completed", "claimed"):
            return False
    return False


def repeated_failures(facts: Facts, settings: Settings) -> list[Diagnostic]:
    task = facts.task
    if task.status in ("done", "archived", "running"):
        return []
    threshold = settings.failure_threshold
    limit = settings.failure_limit or threshold
    failures = task.consecutive_failures
    terminal = _terminal_trip(facts.events)
    if not terminal and failures < threshold:
        return []
    recent = next(
        (r.outcome for r in _newest_first(facts.runs) if r.outcome in ("spawn_failed", "timed_out", "crashed")),
        None,
    )
    actions: list[Action] = []
    if recent == "spawn_failed" and task.assignee and task.assignee != "default":
        doctor, auth = f"hermes -p {task.assignee} doctor", f"hermes -p {task.assignee} auth"
        actions += [
            _hint(f"Verify profile: {doctor}", doctor, suggested=True),
            _hint(f"Fix profile auth: {auth}", auth),
        ]
    elif recent in ("timed_out", "crashed") and task.id:
        actions.append(_log_hint(task.id))
    actions += _recovery(task)
    error = _snippet(task.last_failure_error)
    label = _OUTCOME_LABELS.get(recent or "", "failure")
    if terminal:
        title = "Provider rejected this profile's credential or model — blocked after one attempt"
        detail = (
            "The worker's provider call failed with an error a retry cannot fix (revoked or invalid API key, "
            f"model not found), so the dispatcher blocked the task instead of spending the {limit}-attempt retry "
            f"budget on it. Full last error:\n\n{error}\n\nFix the assignee profile's provider credentials/model, "
            "then unblock the task."
        )
    elif error:
        title = f"Agent {label} x{failures}: {error.splitlines()[0][:160]}"
        detail = (
            f"This task has failed {failures} times in a row (most recent: {label}). Full last error:\n\n{error}"
            f"\n\nThe dispatcher circuit breaker is configured for {limit} consecutive non-success attempts. Fix "
            "the root cause and reclaim or unblock the task to retry."
        )
    else:
        title = f"Agent {label} x{failures} (no error recorded)"
        detail = (
            f"This task has failed {failures} times in a row (most recent: {label}) but no error text was "
            "captured. Check the suggested command or the worker log."
        )
    data: JsonObject = {
        "consecutive_failures": failures,
        "most_recent_outcome": recent,
        "last_error": task.last_failure_error,
        "failure_threshold": threshold,
        "failure_limit": limit,
    }
    severity = Severity.CRITICAL if failures >= threshold * 2 else Severity.ERROR
    return [
        Diagnostic("repeated_failures", severity, title, detail, tuple(actions), facts.now, facts.now, failures, data)
    ]


def repeated_crashes(facts: Facts, settings: Settings) -> list[Diagnostic]:
    task = facts.task
    if task.status in ("done", "archived", "running") or task.consecutive_failures >= settings.failure_threshold:
        return []
    streak, error = 0, None
    for run in _newest_first(facts.runs):
        if run.outcome == "crashed":
            streak += 1
            error = run.error if error is None else error
        elif run.outcome in ("completed", "reclaimed"):
            break
    threshold = settings.crash_threshold
    if streak < threshold:
        return []
    actions = ([_log_hint(task.id)] if task.id else []) + _recovery(task)
    shown = _snippet(error)
    if shown:
        title = f"Agent crashed {streak}x: {shown.splitlines()[0][:160]}"
        detail = f"The last {streak} runs ended with outcome=crashed. Full last error:\n\n{shown}"
    else:
        title = f"Agent crashed {streak}x (no error recorded)"
        detail = (
            f"The last {streak} runs ended with outcome=crashed but no error text was captured. Check the worker "
            "log for more."
        )
    severity = Severity.CRITICAL if streak >= threshold * 2 else Severity.ERROR
    data: JsonObject = {"consecutive_crashes": streak, "last_error": error}
    return [Diagnostic("repeated_crashes", severity, title, detail, tuple(actions), facts.now, facts.now, streak, data)]


def review_dependency_deadlock(facts: Facts, settings: Settings) -> list[Diagnostic]:
    task, graph = facts.task, facts.graph
    if task.status != "blocked" or graph is None:
        return []
    block = next((e for e in reversed(facts.events) if e.kind == "blocked"), None)
    if block is None:
        return []
    reason = str(payload(block).get("reason") or "").strip()
    if not reason.lower().startswith("review-required:"):
        return []
    waiting = [c.id for c in graph.children if c.status == "todo" and c.id]
    if not waiting:
        return []
    actions: list[Action] = []
    if task.id:
        actions.append(
            _hint("Complete the finished implementation phase", f"hermes kanban complete {task.id}", suggested=True)
        )
        actions.append(
            _hint("Or unlink the incorrectly gated reviewer", f"hermes kanban unlink {task.id} {waiting[0]}")
        )
    at = block.created_at or facts.now
    return [
        Diagnostic(
            "review_dependency_deadlock",
            Severity.ERROR,
            f"Review handoff blocks {len(waiting)} dependent task(s)",
            "This implementation is sticky-blocked for review while its downstream task(s) require the "
            "implementation to be done or archived before they can run. Complete the finished phase, unlink the "
            "incorrect dependency, or migrate this workflow to the first-class review lifecycle.",
            tuple(actions),
            at,
            at,
            len(waiting),
            {"blocked_parent_id": task.id, "waiting_child_ids": list[JsonValue](waiting), "block_reason": reason},
        )
    ]


def running_with_open_parents(facts: Facts, settings: Settings) -> list[Diagnostic]:
    task, graph = facts.task, facts.graph
    if task.status != "running" or graph is None:
        return []
    open_parents = [p for p in graph.parents if p.id and p.status not in ("done", "archived")]
    if not open_parents:
        return []
    seen = task.started_at or facts.now
    unlink = f"hermes kanban unlink {open_parents[0].id} {task.id}"
    return [
        Diagnostic(
            "running_with_open_parents",
            Severity.WARNING,
            f"Running while {len(open_parents)} parent(s) are not done",
            "This card is running concurrently with a parent it declares a dependency on, so the parent's work "
            "is not serialised ahead of it and completion will be refused until every parent is done or "
            "archived. Finish the parent, or unlink the edge if it was never meant to gate this run.",
            (_hint("Unlink the parent that should not gate this run", unlink),),
            seen,
            facts.now,
            len(open_parents),
            {"open_parents": [{"id": p.id, "status": p.status} for p in open_parents]},
        )
    ]


def stuck_in_blocked(facts: Facts, settings: Settings) -> list[Diagnostic]:
    if facts.task.status != "blocked":
        return []
    blocked_at = _latest(facts.events, frozenset({"blocked"}))
    if blocked_at == 0:
        return []
    hours = (facts.now - blocked_at) / 3600.0
    if hours < settings.blocked_stale_hours:
        return []
    if any(e.kind in ("commented", "unblocked") and e.created_at > blocked_at for e in facts.events):
        return []
    return [
        Diagnostic(
            "stuck_in_blocked",
            Severity.WARNING,
            f"Task has been blocked for {int(hours)}h",
            f"This task transitioned to blocked {int(hours)}h ago and has had no comments or unblock attempts "
            "since. Blocked tasks are waiting for human input — check the block reason and either unblock with "
            "feedback or answer with a comment.",
            (Action("comment", "Add a comment / unblock the task", suggested=True),),
            blocked_at,
            blocked_at,
            1,
            {"blocked_at": blocked_at, "age_hours": round(hours, 1)},
        )
    ]


def block_unblock_cycling(facts: Facts, settings: Settings) -> list[Diagnostic]:
    """Blocked again after an unblock, `block_cycle_threshold` times inside the window: the unblock is not
    reaching the cause (`stuck_in_blocked` resets on every unblock, so it never sees a fast cycler)."""
    window = settings.block_cycle_window_seconds
    cutoff = facts.now - window
    cycles, unblocked, first, last = 0, False, 0, 0
    for event in facts.events:
        if event.created_at < cutoff:
            continue
        if event.kind == "blocked":
            first = first or event.created_at
            if unblocked:
                cycles, last, unblocked = cycles + 1, event.created_at, False
        elif event.kind == "unblocked":
            unblocked = True
    if cycles < settings.block_cycle_threshold:
        return []
    command = f"hermes kanban events {facts.task.id}"
    actions = (_hint(f"Check block reasons: {command}", command, suggested=True),) if facts.task.id else ()
    return [
        Diagnostic(
            "block_unblock_cycling",
            Severity.WARNING,
            f"Task block→unblock cycled {cycles}x in {int(window / 3600)}h",
            f"This task has been blocked {cycles} times after being unblocked, suggesting the unblock is not "
            "addressing the root cause and the worker keeps hitting the same wall. Review the block reasons in "
            "the event history; a different intervention (reassign, change scope, archive) may be needed.",
            actions,
            first or facts.now,
            last or facts.now,
            cycles,
            {"cycles": cycles, "window_seconds": int(window)},
        )
    ]


def stranded_in_ready(facts: Facts, settings: Settings) -> list[Diagnostic]:
    task, threshold = facts.task, settings.stranded_threshold_seconds
    assignee = task.assignee or ""
    if task.status != "ready" or task.claim_lock or not assignee.strip():
        return []
    since = _latest(facts.events, frozenset({"created", "promoted", "reclaimed", "unblocked"})) or (
        task.created_at or 0
    )
    if since == 0:
        return []
    age = facts.now - since
    if age < threshold:
        return []
    shown = _age(seconds(age))
    actions = (
        Action("reassign", "Reassign to a different worker", {"current_assignee": assignee}),
        _hint("Check dispatcher status", "hermes kanban diagnostics"),
    )
    return [
        Diagnostic(
            "stranded_in_ready",
            _escalate(seconds(age), seconds(threshold)),
            f"Ready for {shown} with no worker",
            f"This task has been ready for {shown} but nothing has claimed it. Common causes: assignee "
            f"{assignee!r} is misspelled, the profile was deleted, or the external worker pool for this lane is "
            "down. Confirm the assignee is correct and that a worker is actually polling for it.",
            actions,
            since,
            since,
            1,
            {
                "ready_since": since,
                "age_seconds": int(age),
                "assignee": assignee,
                "threshold_seconds": int(threshold),
            },
        )
    ]


def stale_running(facts: Facts, settings: Settings) -> list[Diagnostic]:
    """Running an hour past an expired claim with no live recorded worker: nothing will free it."""
    task, grace = facts.task, settings.stale_running_grace_seconds
    expires = task.claim_expires
    if task.status != "running" or expires is None or facts.now - expires < grace:
        return []
    if not (task.claim_lock or "").startswith(facts.host_prefix):
        return []
    beat = task.last_heartbeat_at
    if beat is not None and facts.now - beat <= HEARTBEAT_MAX_STALE:
        return []
    recorded: list[tuple[int, str | None]] = [(task.worker_pid, facts.fingerprint)] if task.worker_pid else []
    for event in facts.events:
        if task.current_run_id is not None and event.run_id != task.current_run_id:
            continue
        found = payload(event)
        pid, started = found.get("pid"), found.get("started_at")
        if event.kind in ("spawned", "worker_bound") and isinstance(pid, int) and pid:
            recorded.append((pid, started if isinstance(started, str) else None))
    if any(facts.live(pid, started) for pid, started in recorded):
        return []
    pids = sorted({pid for pid, _ in recorded})
    late = facts.now - expires
    shown = _age(seconds(late))
    return [
        Diagnostic(
            "stale_running",
            _escalate(seconds(late), seconds(grace)),
            f"Running {shown} past its expired claim with no live worker",
            f"Nothing is executing this card and nothing has reclaimed it: the claim expired {shown} ago, no "
            "heartbeat arrived inside the last hour, and no pid recorded for the run "
            f"({', '.join(str(p) for p in pids) or 'none'}) is alive. The dispatcher declines a reclaim when the "
            "run's owner receipt never resolved, so the card can hold its profile's worker slot indefinitely "
            "while every card queued behind it stays deferred. Check the card's log, then reclaim it.",
            (
                Action("reclaim", "Reclaim the dead claim", suggested=True),
                _hint("Reclaim from the CLI", f"hermes kanban reclaim {task.id}"),
            ),
            expires,
            expires,
            1,
            {
                "claim_expires": expires,
                "expired_seconds": int(late),
                "recorded_pids": list[JsonValue](pids),
                "last_heartbeat_at": beat,
                "grace_seconds": int(grace),
            },
        )
    ]


type Rule = Callable[[Facts, Settings], list[Diagnostic]]

# Order matters: earlier rules print first on a severity tie.
RULES: Final[tuple[Rule, ...]] = (
    hallucinated_cards,
    triage_aux_unavailable,
    prose_phantom_refs,
    repeated_failures,
    repeated_crashes,
    review_dependency_deadlock,
    running_with_open_parents,
    stuck_in_blocked,
    block_unblock_cycling,
    stranded_in_ready,
    stale_running,
)


def diagnose(facts: Facts, settings: Settings = DEFAULTS) -> list[Diagnostic]:
    """Every rule's findings, most severe first, then the most recently seen."""
    found: list[Diagnostic] = []
    for rule in RULES:
        try:
            found += rule(facts, settings)
        except Exception:  # one broken rule must not hide the others, as in `main`
            continue
    found.sort(key=lambda d: (-d.severity.rank, -(d.last_seen_at or 0)))
    return found


MARKS: Final = {Severity.WARNING: "⚠", Severity.ERROR: "!!", Severity.CRITICAL: "!!!"}


def lines(found: Sequence[Diagnostic], indent: str, *, with_kind: bool) -> list[str]:
    """The terminal rendering `show` and `diagnostics` share: suggested actions only."""
    out: list[str] = []
    for d in found:
        head = f"{d.kind}: {d.title}" if with_kind else d.title
        out.append(f"{indent}{MARKS[d.severity]} [{d.severity.value}] {head}")
        bits = [
            f"{k}={','.join(str(x) for x in v)}" if isinstance(v, list) else f"{k}={_py(v)}" for k, v in d.data.items()
        ]
        if bits:
            out.append(f"{indent}   data: {' | '.join(bits)}")
        out += [f"{indent}   → {a.label}" for a in d.actions if a.suggested]
    return out


def _py(value: JsonValue) -> str:
    """`str()` of the value as `main` prints it (Python's own spelling of None, True, a dict)."""
    return str(value)


def settings_of(tree: settings.Tree | None) -> Settings:
    """`main`'s `config_from_runtime_config`: the breaker's `kanban.failure_limit` is the threshold unless
    `kanban.diagnostics` names one, and the triage rule learns whether its auxiliary slots or a main model
    are set."""
    if tree is None:
        return DEFAULTS
    kanban = settings.section(tree.get("kanban"))
    own = settings.section(kanban.get("diagnostics"))
    limit = settings.positive_whole(kanban.get("failure_limit"), settings.DEFAULT_FAILURE_LIMIT)
    explicit = own.get("failure_threshold", own.get("spawn_failure_threshold"))
    auxiliary = settings.section(tree.get("auxiliary"))
    triage = Triage(
        auto_decompose=bool(kanban.get("auto_decompose", True)),
        decomposer_explicit=_slot_set(auxiliary.get("kanban_decomposer")),
        specifier_explicit=_slot_set(auxiliary.get("triage_specifier")),
        main_model_visible=_model_visible(tree.get("model")),
    )
    return Settings(
        failure_threshold=settings.positive_whole(explicit, limit) if explicit is not None else limit,
        failure_limit=settings.positive_whole(own.get("failure_limit"), limit),
        crash_threshold=settings.positive_whole(own.get("crash_threshold"), 2),
        blocked_stale_hours=settings.number(own.get("blocked_stale_hours"), 24.0),
        block_cycle_threshold=settings.positive_whole(own.get("block_cycle_threshold"), 3),
        block_cycle_window_seconds=settings.number(own.get("block_cycle_window_seconds"), 86400.0),
        stranded_threshold_seconds=settings.number(own.get("stranded_threshold_seconds"), 1800.0),
        stale_running_grace_seconds=settings.number(own.get("stale_running_grace_seconds"), 3600.0),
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



__all__ = [
    "Action",
    "Diagnostic",
    "Facts",
    "Settings",
    "Severity",
    "Triage",
    "diagnose",
    "lines",
    "settings_of",
]
