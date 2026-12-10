// statechart view for KanbanOld / KanbanNew: the card as the board shows it.
const parentOpen = (v) => v.linked && !v.pdone;
export const title = "One kanban card, its parent, and the failure breaker";
export const state = (v) => {
  const s = { todo: "To do", ready: "Ready", running: "Running", blocked: "Blocked", done: "Done" }[v.status];
  if (v.status === "blocked") return v.tripped ? "Blocked by the breaker" : "Blocked";
  if (v.tripped) return `${s} though the breaker tripped`;
  if (v.status === "ready" && parentOpen(v)) return "Ready while its parent is open";
  if (v.status === "running" && parentOpen(v)) return "Running, waiting on a parent it linked";
  return s;
};
const labels = {
  WorkerLinksOpenParent: "the worker links an open parent",
  WorkerFails: "the run crashes or times out",
  WorkerCompletes: "the worker completes",
  OperatorReclaims: "a reclaim ends the run",
  OtherCardCompletes: "another card completes (recompute, default limit)",
  DispatcherRecomputes: "the dispatcher recomputes (configured limit)",
  ParentCompletes: "the parent completes",
  OperatorUnblocks: "the operator unblocks",
};
export const step = (action, from, to) => {
  if (action === "DispatcherClaims") return to.status === "running" ? "the dispatcher claims it" : "the claim finds an open parent and demotes it";
  return labels[action] ?? action;
};
