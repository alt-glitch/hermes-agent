"""Multi-card writes. An observer sees either the previous graph or every node and edge."""

import json
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass

from hermes.core.ids import TaskId, task_id
from hermes.core.units import EpochSeconds
from hermes.store.kanban_workflow import Start, TaskProject, Workspace
from hermes.store.kanban_writes import BoardWriter, KanbanRefused, Verdict, _Tx

_PREFIX = "[swarm:blackboard] "


@dataclass(frozen=True)
class WorkerSpec:
    profile: str
    title: str
    skills: tuple[str, ...]


@dataclass(frozen=True)
class Swarm:
    root_id: TaskId
    worker_ids: list[TaskId]
    verifier_id: TaskId
    synthesizer_id: TaskId


class _Batch(BoardWriter):
    """Use normal task transitions against the outer write's transaction and claim check.

    The enclosing writer settles changed dependencies after building the entire graph.
    """

    def __init__(self, writer: BoardWriter, tx: _Tx):
        super().__init__(writer.db, holder=writer.holder)
        self.tx = tx

    def _write[T](self, now: EpochSeconds, change: Callable[[_Tx], T]) -> T:
        return change(self.tx)


def _topology(tx: _Tx, root: TaskId) -> Swarm | None:
    notes = tx.conn.execute("SELECT body FROM task_comments WHERE task_id=? ORDER BY id DESC", (root,))
    for (body,) in notes:
        if not isinstance(body, str) or not body.startswith(_PREFIX):
            continue
        try:
            note = json.loads(body.removeprefix(_PREFIX))
            if note["key"] == "topology":
                data = note["value"]
                return Swarm(root, [task_id(key) for key in data["worker_ids"]], task_id(data["verifier_id"]),
                             task_id(data["synthesizer_id"]))
        except (ValueError, KeyError, TypeError):
            continue
    return None


def swarm(
    writer: BoardWriter, now: EpochSeconds, goal: str, workers: list[WorkerSpec], verifier: str,
    synthesizer: str, *, creator: str, tenant: str | None, priority: int, dedupe: str | None,
    workspace: Workspace, project: TaskProject | None,
) -> Swarm:
    """Create parallel work, a verifier waiting on all outputs, and one final writer."""
    def build(tx: _Tx) -> Swarm:
        batch = _Batch(writer, tx)
        if dedupe:
            existing = tx.conn.execute(
                "SELECT id FROM tasks WHERE idempotency_key=? AND status!='archived' ORDER BY created_at DESC LIMIT 1",
                (dedupe,),
            ).fetchone()
            if existing:
                topology = _topology(tx, task_id(existing[0]))
                if topology is None:
                    raise KanbanRefused("idempotency key already belongs to a task without a swarm topology")
                return topology
        root = batch.create(
            f"Swarm: {goal.splitlines()[0][:80]}", now, assignee=creator.lower(), created_by=creator,
            body="Kanban Swarm v1 planning/root card. This card is completed immediately so parallel workers can "
                 f"start while it remains the shared blackboard and audit anchor.\n\nGoal:\n{goal}",
            tenant=tenant, priority=priority, idempotency_key=dedupe, start=Start.BLOCKED,
            workspace=workspace, project=project, completion_contract="local-only",
        )
        context = (
            f"\n\n## Swarm protocol\n- Swarm root / shared blackboard: `{root}`.\n- Read "
            "sibling/parent handoffs from Kanban context before working.\n- Put machine-readable "
            "facts in completion metadata.\n- Put cross-worker notes on the root task using "
            f"structured comments.\n- Goal: {goal}\n"
        )

        def create(
            title: str, body: str, assignee: str, parents: Sequence[TaskId], skills: tuple[str, ...]
        ) -> TaskId:
            return batch.create(
                title, now, body=body + context, assignee=assignee.lower(), created_by=creator, parents=parents,
                priority=priority, tenant=tenant, workspace=workspace, project=project,
                skills=skills or None, completion_contract="local-only",
            )

        children = [create(w.title, w.title, w.profile, [root], w.skills) for w in workers]
        gate = create(
            "Verify swarm outputs",
            'Review every worker handoff and blackboard update. Gate the swarm: complete only with metadata '
            '{"gate": "pass"} when evidence is sufficient; otherwise block with exact missing work.',
            verifier, children, ("requesting-code-review",),
        )
        final = create(
            "Synthesize swarm outputs",
            "Synthesize the verified worker outputs into the final deliverable. "
            "Do not start until the verifier has passed the gate.",
            synthesizer, [gate], ("humanizer",),
        )
        topology = Swarm(root, children, gate, final)
        note = {"key": "topology", "value": {**asdict(topology), "goal": goal}}
        batch.comment(root, creator, _PREFIX + json.dumps(note, sort_keys=True, ensure_ascii=False), now)
        verdict = batch.complete_by_hand(
            root, now, summary="Swarm topology planned; root remains the shared blackboard.",
            metadata={"kind": "kanban_swarm_v1", "worker_count": len(children), "goal": goal},
        )
        if verdict != Verdict.DONE:
            raise KanbanRefused("could not activate the completed swarm topology")
        return topology

    return writer._write(now, build)
