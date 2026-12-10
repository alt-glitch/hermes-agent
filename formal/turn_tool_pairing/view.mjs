// statechart view for TurnPairingOld / TurnPairingNew: one agent turn as the user and the
// model see it. The new spec has `outcome`; the old one has `settled`/`interrupted`.
const seq = (s) => (Array.isArray(s) ? s : Object.keys(s ?? {}).sort((a, b) => a - b).map((k) => s[k]));
const rows = (v) => seq(v.t);
const exOf = (v, c) => seq(v.ex)[c - 1];
const roundCalls = (v) => (v.round > 0 ? [2 * v.round - 1, 2 * v.round] : []);
const answered = (v, c) => rows(v).some((r) => r.k === "R" && r.c === c);
const pending = (v) => roundCalls(v).filter((c) => !answered(v, c));
const running = (v) => seq(v.ex).some((e) => e === "running");
const used = (v) => seq(v.used);
const isNew = (v) => v.outcome !== undefined;

// A "skipped" row written for a tool that did start.
const stubOverStartedTool = (v) => rows(v).some((r) => r.k === "R" && r.v === "notRun" && exOf(v, r.c) !== "idle");
// A result row that is not in the tool run right after its own call row.
const orphanResult = (v) => {
  const t = rows(v);
  return t.some((r, j) => {
    if (r.k !== "R") return false;
    let i = j - 1;
    while (i >= 0 && t[i].k === "R") i--;
    return !(i >= 0 && t[i].k === "C" && [2 * t[i].c - 1, 2 * t[i].c].includes(r.c));
  });
};
// Some call row whose run right after it lacks one of its results.
const openCall = (v) => {
  const t = rows(v);
  return t.some((r, i) => {
    if (r.k !== "C") return false;
    const run = [];
    for (let j = i + 1; j < t.length && t[j].k === "R"; j++) run.push(t[j].c);
    return [2 * r.c - 1, 2 * r.c].some((c) => !run.includes(c));
  });
};

const newState = (v) => {
  if (v.phase === "Ready") return "Waiting for your message";
  if (v.phase === "Exited") return running(v) ? "Turn over, a tool still running" : "Turn over, every call answered";
  if (v.outcome === "End") return pending(v).length ? "Turn ending, calls still open" : "Turn ending, no call open";
  const tag = used(v).includes("compress") ? " (older rounds summarised)" : "";
  return (v.phase === "Request" ? "Asking the model" : "Tool calls open") + tag;
};

const oldState = (v) => {
  if (v.phase === "Ready") return "Waiting for your message";
  if (v.phase === "Exited") return openCall(v) ? "Turn over, a call left unanswered" : "Turn over";
  if (stubOverStartedTool(v)) return "A 'skipped' row stands for a tool that ran";
  if (orphanResult(v)) return "A result sits after the task replay (the sender drops it, stubs its call)";
  if (v.phase === "Request") return v.interrupted ? "Stop pressed, between requests" : "Asking the model";
  if (v.conc) return v.interrupted ? "Stop pressed, concurrent tools running" : "Concurrent tool round";
  return v.interrupted ? "Stop pressed, sequential round" : "Sequential tool round";
};

export const title = "One agent turn: tool calls and their results";

export const state = (v) => (isNew(v) ? newState(v) : oldState(v));

export const group = (v) => {
  if (v.phase === "Ready") return "idle";
  if (v.phase === "Exited") return "done";
  if (isNew(v) && v.outcome === "End") return "closing";
  return v.phase === "Request" ? "model" : "tools";
};

export const colors = { idle: "tan", model: "blue", tools: "teal", closing: "orange", done: "purple" };

const endsTurn = "the turn ends: an answer, an API failure, a cut stream or stop";

export const step = (action, from, to) => {
  const name = action.replace(/\(.*$/s, ""); // TLC names a parameterised step "Name(args)"
  switch (name) {
    case "UserSends":
      return "you send a message";
    case "ProviderReturnsText":
    case "ApiErrorEndsTurn":
      return isNew(from) ? endsTurn : name === "ApiErrorEndsTurn" ? "the API call fails for good" : "the model answers in text";
    case "StreamTruncatesToolCall":
      if (isNew(from)) return to.outcome === "End" ? endsTurn : null; // the retry stays in place
      return to.phase === "Exited" ? "a tool call is cut mid-stream, the turn gives up" : null;
    case "UserInterrupts":
      if (!isNew(from)) return "you press stop";
      return from.phase === "Request" ? endsTurn : "you press stop, or saving the tool-call row fails";
    case "TurnEndsOnInterrupt":
      return "the next request sees the stop";
    case "ProviderReturnsToolCalls":
      return rows(to).some((r) => r.k === "R" && r.v === "error") && !rows(from).some((r) => r.k === "R" && r.v === "error")
        ? "the model asks for two tools, one unknown (answered with an error row)"
        : "the model asks for two tools";
    case "ToolStarts":
      return "a tool starts";
    case "ToolReturns":
      if (from.phase === "Exited") return isNew(from) ? "a late tool result is refused" : "a late tool result goes nowhere";
      return isNew(from) ? "a running tool's result is appended" : "a tool returns";
    case "ConcurrentBatchSettles":
      return from.interrupted ? "after a short wait the batch writes 'skipped' for every slot without a result" : "the batch appends its results";
    case "SequentialSkipsRest":
      return "the rest are written as 'skipped'";
    case "RoundCompletes":
      return "every call answered, next request";
    case "PersistFails":
      return isNew(from) ? "you press stop, or saving the tool-call row fails" : "saving the tool-call row fails";
    case "CompressorRuns":
      if (!isNew(from))
        return pending(from).length
          ? "the compressor runs mid-round and appends the task replay after the open call"
          : "the compressor folds older rounds and appends the task replay";
      return from.phase === "Tools" ? "the compressor runs mid-round, the open round stays" : "the compressor folds closed rounds";
    case "TurnScopeExits":
      return pending(from).length ? "the turn's one exit closes each open call once" : "the turn's one exit";
    case "TurnOver":
      return null;
    default:
      return action;
  }
};
