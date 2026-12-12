"""Build a parallel workflow with a shared planning card and two gates."""

import json
from dataclasses import asdict

from hermes.kanban.tasks import resolve_workspace, skill_names
from hermes.services.kanban.listing import Request
from hermes.services.kanban.verbs import Board, Flags, _err, _now
from hermes.store.kanban_graph import WorkerSpec, swarm


def command(request: Request, board: Board, flags: Flags) -> int:
    workers = []
    for index, value in enumerate(flags.words("worker"), 1):
        parts = [part.strip() for part in value.split(":", 2)]
        if len(parts) < 2:
            return _err("kanban swarm: worker must be profile:title or profile:title:skill,skill", 2)
        if not parts[0] or not parts[1]:
            field = "profile" if not parts[0] else "title"
            return _err(f"kanban swarm: workers[{index}].{field} is required", 2)
        skills = [name.strip() for name in parts[2].split(",") if name.strip()] if len(parts) == 3 else []
        workers.append(WorkerSpec(parts[0], parts[1], tuple(skill_names(skills) or ())))
    if not workers:
        return _err("kanban swarm: at least one --worker is required", 2)
    goal = (flags.text("goal") or "").strip()
    verifier = (flags.text("verifier") or "").strip()
    synthesizer = (flags.text("synthesizer") or "").strip()
    if not goal or not verifier or not synthesizer:
        return _err("kanban swarm: goal, verifier and synthesizer are required", 2)
    workspace, project = resolve_workspace(request.home.path, board.entry, None)
    result = swarm(
        board.writer, _now(), goal, workers, verifier, synthesizer, creator=flags.text("created_by") or request.profile,
        tenant=flags.text("tenant"), priority=flags.number("priority") or 0, dedupe=flags.text("idempotency_key"),
        workspace=workspace, project=project,
    )
    if flags.flag("json"):
        print(json.dumps(asdict(result), indent=2))
    else:
        print(f"Swarm root: {result.root_id}\nWorkers: {', '.join(result.worker_ids)}\n"
              f"Verifier: {result.verifier_id}\nSynthesizer: {result.synthesizer_id}")
    return 0
