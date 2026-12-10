// Statechart view for CachePrefixOld / CachePrefixNew: operator words for states and arrows.
export const title = "Prompt-cache prefix (tools[] + system prompt) over one conversation";

const vals = (s) => (Array.isArray(s) ? s : Object.values(s || {}));
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

// The last two requests broke the rule (same reset count, different prefix bytes).
const broken = (v) =>
  v.last.ok && v.cur.ok && v.last.resets === v.cur.resets &&
  !(same(vals(v.last.tools), vals(v.cur.tools)) && same(v.last.sys, v.cur.sys));

const prefix = (v) => {
  if (!v.history) return "no message sent yet";
  if (broken(v)) return "last two requests differ: cache broken";
  if (v.resets > 0) return "rebuilt at compression or a documented reset";
  return "pinned by the first message";
};

// The check_fn verdict, the session title, memory, skills and the process are left out of the
// state on purpose: an event that only moves them is a self-loop, listed under the chart.
export const state = (v) => ({
  Prefix: prefix(v),
  "MCP server": v.mcpUp ? "its tool is registered" : "not connected",
});

export const group = (v) => (prefix(v).startsWith("last two") ? "broken" : v.resets > 0 ? "rebuilt" : "pinned");
export const colors = { pinned: "teal", rebuilt: "blue", broken: "orange" };

const LABELS = {
  McpServerConnects: "a slow MCP server connects",
  McpSendsListChanged: "the MCP server sends tools/list_changed",
  CheckFnFlips: "a check_fn verdict flips",
  SessionTitleChanges: "the session title changes",
  MemoryWritten: "the memory tool writes MEMORY.md",
  SkillInstalled: "a skill is installed",
  UserUndoes: "you /undo the last turn",
  UserSwitchesModel: "you /model to another model",
  ProviderFailsOver: "the provider fails over",
  ProcessRestarts: "Hermes restarts and resumes the session",
  ContextCompressed: "context is compressed",
  UserReloadsMcp: "you /reload mcp",
  Finished: null,
};

export const step = (action, from, to) => {
  if (action === "RequestSent") {
    if (!from.history) return "you send the first message [pins tools[] and the prompt]";
    if (broken(to)) return "you send a message [tools[] or the prompt changed]";
    return "you send a message";
  }
  return LABELS[action] ?? action;
};
