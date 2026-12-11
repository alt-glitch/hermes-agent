"""Delegation: `delegate_task`'s children, each a `Session` of its own, joined inside the call or
run in the background with their results delivered between turns exactly once; and the fork that
answers a side question (`/btw`).

- `spec`: `ChildSpec`, what makes a session a child (read by `session` at open).
- `tasks`: the call's arguments parsed into `Task`s, or the refusal the model reads.
- `child`: opening and running one child; its brief, its block, its failure copy.
- `entries`: a child's result entry, its tool trace and the summary budget.
- `schema`: a task's output contract and its one correction turn.
- `live`: the live transcripts and manifest under `cache/delegation/live/`.
- `calls`: `Delegations`, one conversation's calls, live children and background units.
- `control`: the `list`, `steer`, `stop` and `continue` actions.
- `frames`: the completion message a background unit re-enters as, and owner-death recovery.
- `fork`: the side-question fork.
- `texts.json`: every model-facing text, `main`'s wording.
"""

from hermes.agent.delegation.spec import ChildSpec

__all__ = ["ChildSpec"]
