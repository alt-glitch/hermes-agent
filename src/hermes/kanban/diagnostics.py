"""Read-only Kanban diagnostics. The same findings feed an individual card and the board report."""

import math
from collections.abc import Iterable
from dataclasses import dataclass, field

from hermes.core.config.store import Config
from hermes.core.config.views import AuxiliarySection, KanbanSection, ModelSection
from hermes.kanban.workers import host_prefix, still_running
from hermes.store.kanban import Task, TaskEvent, TaskRun

RANK = {"warning": 0, "error": 1, "critical": 2}


@dataclass(frozen=True)
class Action:
    kind: str
    label: str
    payload: dict[str, object] = field(default_factory=dict)
    suggested: bool = False


@dataclass(frozen=True)
class Finding:
    kind: str
    severity: str
    title: str
    detail: str
    actions: list[Action]
    first_seen_at: int
    last_seen_at: int
    data: dict[str, object]
    count: int = 1
    run_id: int | None = None


def _cli(label: str, command: str, suggested: bool = False) -> Action:
    return Action("cli_hint", label, {"command": f"hermes {command}"}, suggested)


def _recover(task: Task) -> list[Action]:
    running = task.status == "running"
    actions = [Action("reclaim", "Reclaim task")] if running else []
    return [*actions, Action("reassign", "Reassign to different profile", {"reclaim_first": running})]


def _number(value: object, default: float) -> float:
    try:
        parsed = float(str(value))
    except ValueError:
        return default
    return parsed if math.isfinite(parsed) and parsed >= 0 else default


def _payload(event: TaskEvent) -> dict[str, object]:
    return event.payload if isinstance(event.payload, dict) else {}


def _age(elapsed: int, threshold: float) -> tuple[str, str]:
    label = f"{elapsed / 3600:.1f}h" if elapsed >= 3600 else f"{elapsed // 60}m"
    severity = "critical" if elapsed >= threshold * 6 else "error" if elapsed >= threshold * 2 else "warning"
    return label, severity


def _explicit(config: Config, slot: str) -> bool:
    auxiliary = config.view(AuxiliarySection)
    route = auxiliary.kanban_decomposer if slot == "auxiliary.kanban_decomposer" else auxiliary.triage_specifier
    return route.provider.strip().lower() not in ("", "auto") or bool(
        route.model.strip() or route.base_url.strip() or route.api_key
    )


def _triage(task: Task, config: Config, now: int) -> Iterable[Finding]:
    auto = config.view(KanbanSection).auto_decompose
    primary, alternate = "auxiliary.kanban_decomposer", "auxiliary.triage_specifier"
    if not auto:
        primary, alternate = alternate, primary
    model = config.view(ModelSection)
    visible = model.provider and (model.default or model.unknown.get("model") or model.unknown.get("name"))
    if visible or _explicit(config, primary):
        return
    actions = [_cli(f"Configure {primary}", f"config set {primary}.provider auto", True)]
    if not _explicit(config, alternate):
        actions.append(_cli(f"Or configure fallback {alternate}", f"config set {alternate}.provider auto"))
    if not auto:
        actions.append(_cli(f"Specify manually: hermes kanban specify {task.id}", f"kanban specify {task.id}"))
    yield Finding(
        "triage_aux_unavailable", "warning", f"Triage {'decomposer' if auto else 'specifier'} has no usable model",
        f"Configure {primary} directly or set a main model that the automatic provider can use.",
        actions, now, now, {"task_id": task.id, "auto_decompose": auto, "primary_slot": primary,
                            "main_model_visible": False},
    )


def _references(task: Task, events: list[TaskEvent]) -> Iterable[Finding]:
    last = max((e.id for e in events if e.kind in {"completed", "edited"}), default=-1)
    for event, kind, field_name, title, detail in (
        ("completion_blocked_hallucination", "hallucinated_cards", "phantom_cards",
         "Worker claimed cards that don't exist",
         "Completion was blocked. Check that each new card was created by this worker and has a valid id."),
        ("suspected_hallucinated_references", "prose_phantom_refs", "phantom_refs",
         "Completion summary references unknown task ids",
         "The completion summary mentions task ids that don't resolve in this board's database. "
         "The completion itself succeeded, but downstream consumers parsing the summary may be "
         "pointed at cards that never existed."),
    ):
        hits = [e for e in events if e.id > last and e.kind == event]
        if not hits:
            continue
        ids = [
            value for hit in hits if isinstance(values := _payload(hit).get(field_name), list)
            for value in values if isinstance(value, str)
        ]
        blocked = field_name == "phantom_cards"
        actions = [Action("comment", "Add a comment explaining what to do")] if blocked else []
        yield Finding(
            kind, "error" if blocked else "warning", title, detail, actions + _recover(task),
            hits[0].created_at, hits[-1].created_at,
            {"phantom_ids" if blocked else field_name: list(dict.fromkeys(ids))}, len(hits),
        )


def _failures(
    task: Task, events: list[TaskEvent], runs: list[TaskRun], now: int, settings: dict[str, object], limit: int,
) -> Iterable[Finding]:
    if task.status in {"done", "archived", "running"}:
        return
    threshold = int(_number(settings.get("failure_threshold", settings.get("spawn_failure_threshold")), limit)) or 3
    breaker = next((e for e in reversed(events)
                    if e.kind in {"gave_up", "unblocked", "promoted", "completed", "claimed"}), None)
    terminal = breaker and breaker.kind == "gave_up" and _payload(breaker).get("terminal_provider")
    count = task.consecutive_failures or 0
    log = _cli(f"Check logs: hermes kanban log {task.id}", f"kanban log {task.id}", True)
    if terminal or count >= threshold:
        labels = {"spawn_failed": "spawn", "timed_out": "timeout", "crashed": "crash"}
        outcome = next((r.outcome for r in reversed(runs) if r.outcome in labels), None)
        label = labels.get(outcome or "", "failure")
        actions = []
        if outcome == "spawn_failed" and task.assignee and task.assignee != "default":
            doctor = f"-p {task.assignee} doctor"
            auth = f"-p {task.assignee} auth"
            actions = [
                _cli(f"Verify profile: hermes {doctor}", doctor, True), _cli(f"Fix profile auth: hermes {auth}", auth)
            ]
        elif outcome in {"timed_out", "crashed"}:
            actions = [log]
        error = (task.last_failure_error or "").strip()
        title = f"Agent {label} x{count}" + (f": {error.splitlines()[0][:160]}" if error else " (no error recorded)")
        if terminal:
            title = "Provider rejected this profile's credential or model — blocked after one attempt"
        yield Finding(
            "repeated_failures", "critical" if count >= threshold * 2 else "error", title,
            f"The dispatcher blocks after {limit} consecutive failures. Check the worker profile and log "
            f"before retrying. {error[:500]}".strip(), actions + _recover(task), now, now,
            {"consecutive_failures": count, "most_recent_outcome": outcome, "last_error": task.last_failure_error,
             "failure_threshold": threshold, "failure_limit": limit}, count,
        )
    if count >= threshold:
        return
    crashes = []
    for run in reversed(runs):
        if run.outcome in {"completed", "reclaimed"}:
            break
        if run.outcome == "crashed":
            crashes.append(run)
    threshold = int(_number(settings.get("crash_threshold"), 2)) or 2
    if len(crashes) >= threshold:
        error = next((run.error for run in crashes if run.error), None)
        summary = f": {error.splitlines()[0][:160]}" if error else " (no error recorded)"
        yield Finding(
            "repeated_crashes", "critical" if len(crashes) >= threshold * 2 else "error",
            f"Agent crashed {len(crashes)}x{summary}", "Check the worker log before retrying the task.",
            [log, *_recover(task)], now, now, {"consecutive_crashes": len(crashes), "last_error": error}, len(crashes),
        )


def _blocked(
    task: Task, events: list[TaskEvent], now: int, cfg: dict[str, object], children: list[Task],
) -> Iterable[Finding]:
    latest = next((e for e in reversed(events) if e.kind == "blocked"), None)
    if task.status == "blocked" and latest:
        reason = str(_payload(latest).get("reason") or "").strip()
        waiting = [child.id for child in children if child.status == "todo"]
        if waiting and reason.lower().startswith("review-required:"):
            yield Finding(
                "review_dependency_deadlock", "error", f"Review handoff blocks {len(waiting)} dependent task(s)",
                "A reviewer cannot start until its dependency finishes. Check the link and finish the implementation.",
                [_cli("Complete the finished implementation phase", f"kanban complete {task.id}", True),
                 _cli("Or unlink the incorrectly gated reviewer", f"kanban unlink {task.id} {waiting[0]}")],
                latest.created_at or now, latest.created_at or now,
                {"blocked_parent_id": task.id, "waiting_child_ids": waiting, "block_reason": reason}, len(waiting),
            )
        since = max(e.created_at for e in events if e.kind == "blocked")
        hours = (now - since) / 3600
        if since and hours >= _number(cfg.get("blocked_stale_hours"), 24) and not any(
            e.kind in {"commented", "unblocked"} and e.created_at > since for e in events
        ):
            yield Finding(
                "stuck_in_blocked", "warning", f"Task has been blocked for {int(hours)}h",
                f"This task transitioned to blocked {int(hours)}h ago and has had no comments or "
                "unblock attempts since. Blocked tasks are waiting for human input — check the block "
                "reason and either unblock with feedback or answer with a comment.",
                [Action("comment", "Add a comment / unblock the task", suggested=True)], since, since,
                {"blocked_at": since, "age_hours": round(hours, 1)},
            )
    window = _number(cfg.get("block_cycle_window_seconds"), 86400)
    first = recent = cycles = 0
    unblocked = False
    for event in events:
        if event.created_at < now - window:
            continue
        if event.kind == "unblocked":
            unblocked = True
        elif event.kind == "blocked":
            first = first or event.created_at
            if unblocked:
                cycles += 1
                recent = event.created_at
                unblocked = False
    if cycles >= (_number(cfg.get("block_cycle_threshold"), 3) or 3):
        yield Finding(
            "block_unblock_cycling", "warning", f"Task block→unblock cycled {cycles}x in {int(window / 3600)}h",
            "Check why the worker keeps blocking after each unblock. Consider reassigning or changing scope.",
            [_cli(f"Check block reasons: hermes kanban show {task.id}", f"kanban show {task.id}", True)],
            first or now, recent or now, {"cycles": cycles, "window_seconds": int(window)}, cycles,
        )


def _running(
    task: Task, events: list[TaskEvent], now: int, cfg: dict[str, object], parents: list[Task],
) -> Iterable[Finding]:
    pending = [{"id": p.id, "status": p.status} for p in parents if p.status not in {"done", "archived"}]
    if pending:
        yield Finding(
            "running_with_open_parents", "warning", f"Running while {len(pending)} parent(s) are not done",
            "Verify the dependencies before allowing the worker to finish.",
            [_cli("Unlink the parent that should not gate this run",
                  f"kanban unlink {pending[0]['id']} {task.id}", True)],
            task.started_at or now, now, {"open_parents": pending}, len(pending),
        )
    grace = _number(cfg.get("stale_running_grace_seconds"), 3600)
    expires, heartbeat = task.claim_expires, task.last_heartbeat_at
    if expires is None or now - expires < grace or not (task.claim_lock or "").startswith(host_prefix()):
        return
    if heartbeat is not None and now - heartbeat <= 3600:
        return
    receipts = [(task.worker_pid, task.worker_started_at)]
    for event in events:
        if task.current_run_id is not None and event.run_id != task.current_run_id:
            continue
        if event.kind in {"spawned", "worker_bound"}:
            data = _payload(event)
            pid = data.get("pid")
            if isinstance(pid, int) and 0 < pid < 2**31:
                stamp = data.get("started_at")
                receipts.append((pid, stamp if isinstance(stamp, str) else None))
    if any(still_running(pid, stamp) for pid, stamp in receipts if pid):
        return
    age, severity = _age(now - expires, grace)
    pids = sorted({pid for pid, _ in receipts if pid})
    yield Finding(
        "stale_running", severity, f"Running {age} past its expired claim with no live worker",
        f"The claim expired {age} ago. No recent heartbeat or live worker was found for this run. "
        "Check the log and reclaim the worker slot.",
        [Action("reclaim", "Reclaim the dead claim", suggested=True),
         _cli("Reclaim from the CLI", f"kanban reclaim {task.id}")], expires, expires,
        {"claim_expires": expires, "expired_seconds": now - expires, "recorded_pids": pids,
         "last_heartbeat_at": heartbeat, "grace_seconds": int(grace)},
    )


def inspect(
    task: Task, events: list[TaskEvent], runs: list[TaskRun], parents: list[Task], children: list[Task],
    now: int, *, config: Config | None = None, severity: str | None = None,
) -> list[Finding]:
    section = config.view(KanbanSection) if config else None
    settings = section.unknown.get("diagnostics") if section else None
    cfg: dict[str, object] = dict(settings) if isinstance(settings, dict) else {}
    limit = int(_number(section.failure_limit if section else None, 2)) or 2
    findings = list(_references(task, events))
    if config and task.status == "triage":
        findings.extend(_triage(task, config, now))
    findings.extend(_failures(task, events, runs, now, cfg, limit))
    findings.extend(_blocked(task, events, now, cfg, children))
    if task.status == "running":
        findings.extend(_running(task, events, now, cfg, parents))
    if task.status == "ready" and not task.claim_lock and (task.assignee or "").strip():
        threshold = _number(cfg.get("stranded_threshold_seconds"), 1800)
        since = max((e.created_at for e in events if e.kind in {"created", "promoted", "reclaimed", "unblocked"}),
                    default=0) or task.created_at
        if since and now - since >= threshold:
            age, level = _age(now - since, threshold)
            findings.append(Finding(
                "stranded_in_ready", level, f"Ready for {age} with no worker",
                f"This task has been ready for {age} but nothing has claimed it. Common causes: "
                f"assignee {task.assignee!r} is misspelled, the profile was deleted, or the external worker "
                "pool for this lane is down. Confirm the assignee is correct and that a worker is "
                "actually polling for it.",
                [Action("reassign", "Reassign to a different worker", {"current_assignee": task.assignee}),
                 _cli("Check dispatcher status", "kanban diagnostics")], since, since,
                {"ready_since": since, "age_seconds": now - since, "assignee": task.assignee,
                 "threshold_seconds": int(threshold)},
            ))
    active = [d for d in findings if RANK[d.severity] >= RANK.get(severity or "", 0)]
    return sorted(active, key=lambda d: (-RANK[d.severity], -d.last_seen_at))
