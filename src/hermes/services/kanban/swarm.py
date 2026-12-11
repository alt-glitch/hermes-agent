"""`hermes kanban swarm`: a Kanban Swarm v1 graph in one go (parallel workers -> verifier -> synthesizer under a
planning root that stays the shared blackboard), `main`'s screens. The graph is written by
`hermes.store.kanban_writes.create_swarm` in one transaction; there is no second scheduler: the ordinary
dispatcher runs the cards.
"""

import json
import sys
import time

from hermes.core.units import epoch_seconds
from hermes.services.kanban import Invocation, _request
from hermes.services.kanban.verbs import Board, Flags, _run
from hermes.store.kanban_transaction import KanbanRefused
from hermes.store.kanban_writes import SwarmWorker, create_swarm


def worker_of(raw: str) -> SwarmWorker:
    """`--worker PROFILE:TITLE[:SKILL,SKILL]`."""
    parts = [p.strip() for p in raw.split(":", 2)]
    if len(parts) < 2:
        raise ValueError("worker must be profile:title or profile:title:skill,skill")
    skills = tuple(s.strip() for s in parts[2].split(",") if s.strip()) if len(parts) == 3 and parts[2] else ()
    return SwarmWorker(parts[0], parts[1], skills)


def skills_of(worker: SwarmWorker, toolsets: frozenset[str]) -> SwarmWorker:
    """Its skills stripped and deduplicated; toolset names (a common mix-up: `web`, `terminal`) are refused all
    at once, as `main` refuses them on any task."""
    cleaned: list[str] = []
    confused = [name for name in worker.skills if name.casefold() in toolsets]
    if confused:
        quoted = ", ".join(repr(n) for n in confused)
        noun = "is a toolset name" if len(confused) == 1 else "are toolset names"
        raise KanbanRefused(
            f"{quoted} {noun}, not skill name(s). Put toolsets in the assignee profile's `toolsets:` config instead"
            " of per-task skills. Skills are named skill bundles (e.g. `blogwatcher`, `github-code-review`);"
            " toolsets are runtime capabilities (e.g. `web`, `browser`, `terminal`)."
        )
    for name in worker.skills:
        if name not in cleaned:
            cleaned.append(name)
    return SwarmWorker(worker.profile, worker.title, tuple(cleaned))


def _toolsets() -> frozenset[str]:
    from hermes.tools.toolsets import Table

    return frozenset(name.casefold() for name in Table.load().names())


def _swarm(board: Board, flags: Flags, profile: str) -> int:
    try:
        workers = [worker_of(raw) for raw in flags.words("worker")]
    except ValueError as error:
        print(f"kanban swarm: {error}", file=sys.stderr)
        return 2
    if not workers:
        print("kanban swarm: at least one --worker is required", file=sys.stderr)
        return 2
    if any(w.skills for w in workers):
        known = _toolsets()
        workers = [skills_of(w, known) for w in workers]
    made = create_swarm(
        board.store.db,
        epoch_seconds(time.time()),
        goal=flags.text("goal") or "",
        workers=workers,
        verifier=flags.text("verifier") or "",
        synthesizer=flags.text("synthesizer") or "",
        created_by=flags.text("created_by") or profile,
        tenant=flags.text("tenant"),
        priority=flags.number("priority") or 0,
        idempotency_key=flags.text("idempotency_key"),
    )
    if flags.flag("json"):
        shown = {
            "root_id": made.root,
            "worker_ids": list(made.workers),
            "verifier_id": made.verifier,
            "synthesizer_id": made.synthesizer,
        }
        print(json.dumps(shown, indent=2))
        return 0
    print(
        f"Swarm root: {made.root}\nWorkers: {', '.join(made.workers)}\nVerifier: {made.verifier}\n"
        f"Synthesizer: {made.synthesizer}"
    )
    return 0


def swarm_command(ctx: Invocation) -> int:
    """`hermes kanban swarm`."""
    request = _request(ctx)
    return _run(request, lambda board, flags: _swarm(board, flags, request.profile))


__all__ = ["skills_of", "swarm_command", "worker_of"]
