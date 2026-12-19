"""Delegation: `delegate_task`'s children, each a `Session` of its own, joined inside the call or
run in the background with their results delivered between turns exactly once; and the fork that
answers a side question (`/btw`).

- `spec`: `ChildSpec`, what makes a session a child (read by `session` at open).
- `tasks`: the call's arguments parsed into `Task`s, or the refusal the model reads.
- `child`: opening and running one child; its brief (images as parts or hints), its block, its failure copy.
- `backends`: the session's delegation backend (`delegation.backend`: Hermes' own or a plugin's) and each task's
  route from it; the schema it adds to delegate_task.
- `routing`: the child's route (`delegation.model` / `provider` / `base_url` / `api_key`), level and fallback chain.
- `watch`: a running child's liveness: the inactivity window, its budget warning, the stale verdict.
- `entries`: a child's result entry, its tool trace and the summary budget.
- `schema`: a task's output contract and its one correction turn.
- `live`: the live transcripts and manifest under `cache/delegation/live/`.
- `calls`: `Delegations`, one conversation's calls, live children and background units (one per
  `group` with `delegation.independent_completions`).
- `control`: the `list`, `steer`, `stop` and `continue` actions.
- `frames`: the completion message a background unit re-enters as, and owner-death recovery.
- `fork`: the side-question fork.
- `texts.json`: every model-facing text, `main`'s wording.
"""

from hermes.agent.delegation.spec import ChildSpec

__all__ = ["ChildSpec"]

# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ += [
    "backends",
    "calls",
    "child",
    "control",
    "entries",
    "fork",
    "frames",
    "live",
    "review",
    "routing",
    "schema",
    "spec",
    "tasks",
    "watch",
]
