// statechart view for the three gateway_session specs, told by which variables a state has:
//   GatewaySession{Old,New}: `delivered` (old has fifo/buf/leftover, new has one `inbox`);
//   TuiClaim{Old,New}: `k` and `s` (old has the `running` bool, new has the `claim` token);
//   EventSeq{Old,New}: `nextSeq` (old stamps and writes in two steps, new in one).
const seq = (s) => (Array.isArray(s) ? s : Object.keys(s ?? {}).sort((a, b) => a - b).map((k) => s[k]));
const set = (s) => (Array.isArray(s) ? s : Object.values(s ?? {}));
const name = (action) => action.replace(/\(.*$/s, ""); // TLC names a parameterised step "Name(args)"
const isGateway = (v) => v.delivered !== undefined;
const isClaim = (v) => v.k !== undefined;
const NONE = 99;

// ---- GatewaySession ------------------------------------------------------------------------
const gwNew = (v) => v.inbox !== undefined;
const stale = (v) => seq(v.chat).some((w) => w.g !== w.at);
const undelivered = (v) => {
  const got = new Set([...seq(v.delivered), ...set(v.cancelled)]);
  for (let m = 1; m <= v.arrived; m++) if (!got.has(m)) return true;
  return false;
};
const queued = (v) => seq(gwNew(v) ? v.inbox : v.fifo).length > 0;

const gwState = (v) => {
  if (stale(v)) return "The chat shows a reply from before Stop";
  if (v.phase === "idle") {
    if (v.out !== NONE) return v.out === v.gen ? "Turn over, its reply waits to be sent" : "Turn over, a reply from before Stop waits";
    if (queued(v)) return "Idle, a message is queued";
    if (undelivered(v)) return "Idle, a message never reached the model";
    return "Idle";
  }
  if (v.phase === "running") return "Turn running";
  if (v.phase === "firstResp") return "Sending the reply, then a follow-up turn";
  return v.gen > v.turnGen ? "Turn stopped, winding down" : "Last model reply given, turn not yet released";
};
const gwGroup = (v) => {
  if (v.phase === "idle") return v.out !== NONE ? "egress" : "idle";
  return v.phase === "firstResp" ? "egress" : "turn";
};

const gwStep = (action, from, to) => {
  switch (name(action)) {
    case "MessageArrives":
      if (gwNew(from)) return "a message arrives and joins the inbox";
      return seq(to.buf).length > seq(from.buf).length
        ? "a steer arrives, the agent buffers it"
        : "a message arrives and joins the FIFO";
    case "TurnStartsFromFifo":
    case "TurnTakesInboxHead":
      return "the next queued message starts a turn";
    case "AgentTakesSteerAtToolBoundary":
    case "TurnTakesSteerAtToolBoundary":
      return "after a tool call the model reads the steer";
    case "AgentFinishes":
      return "the model gives its last reply";
    case "RunnerDrains":
      if (to.phase === "firstResp") return "the runner sends the reply first, keeping the leftover steer";
      return from.turnGen !== from.gen ? "the runner drops the stopped turn's reply" : "the runner releases the session";
    case "TurnEnds":
      return "the turn ends; its reply is stamped with its generation";
    case "FinalSent":
      return from.out === from.gen || !gwNew(from) ? "the reply is sent" : "the send is refused: generation changed";
    case "FollowUpStarts":
      return "the leftover steer starts a follow-up turn";
    case "StopAccepted":
      return "you send Stop";
    case "Done":
      return null;
    default:
      return action;
  }
};

// ---- TuiClaim ------------------------------------------------------------------------------
const claimNew = (v) => v.claim !== undefined;
const live = (v) => set(v.live);
const claimed = (v) => (claimNew(v) ? v.claim !== "none" : v.running);

const claimState = (v) => {
  const l = live(v);
  if (l.length === 2) return "Two turns on one agent";
  if (l.length === 1) {
    const who = l[0] === "K" ? "Auto-continue turn" : "Your turn";
    return claimed(v) ? `${who} running` : `${who} running, session marked idle`;
  }
  if (v.k === "claimed") return claimed(v) ? "Auto-continue holds the claim, waiting for its slot" : "Auto-continue waiting for its slot, claim cleared";
  if (v.s === "checked") return "prompt.submit saw the session idle";
  return "No turn";
};
const claimGroup = (v) => (live(v).length === 2 ? "broken" : live(v).length === 1 ? "turn" : "idle");

const claimStep = (action, from, to) => {
  switch (name(action)) {
    case "KickoffClaims":
      return "auto-continue claims the session";
    case "KickoffRunsBody":
      return "auto-continue gets its slot and starts the turn";
    case "KickoffAbandons":
      return "auto-continue sees the Stop and lets go";
    case "SubmitChecks":
      return to.s === "body" ? "you submit a prompt and it starts" : "you submit a prompt; the session reads idle";
    case "SubmitClaims":
      return to.s === "body" ? "prompt.submit claims and starts the turn" : "prompt.submit loses the claim and queues";
    case "StopArrives":
      return "you press Stop";
    case "TurnBodyEnds":
      return "a turn ends";
    case "Done":
      return null;
    default:
      return action;
  }
};

// ---- EventSeq ------------------------------------------------------------------------------
const pcs = (v) => Object.values(v.pc ?? {});
const stamped = (v) => v.nextSeq - 1;
const gap = (v) => set(v.got).length < stamped(v);

const seqState = (v) => {
  const waiting = pcs(v).some((p) => p === "stamped");
  if (v.sock === "down") return waiting ? "Socket dropped, a numbered frame not yet written" : "Socket dropped";
  const where = v.sock === "back" ? "Reconnected" : "Connected";
  if (waiting) return `${where}, a numbered frame not yet written`;
  if (stamped(v) === 0) return `${where}, nothing sent yet`;
  const order = seq(v.wire).some((q, i, w) => i > 0 && w[i - 1] > q);
  if (order) return `${where}, frames arrived out of order`;
  if (gap(v)) return `${where}, the client is missing a frame`;
  return `${where}, the client has every frame`;
};
const seqGroup = (v) => (v.sock === "down" ? "down" : "up");

const seqStep = (action, from, to) => {
  const t = Object.keys(from.pc ?? {}).find((k) => from.pc[k] !== to.pc[k]);
  const who = t === "turn" ? "the turn's message.complete" : t === "tool" ? "a tool's progress frame" : "a notice";
  switch (name(action)) {
    case "ThreadStamps":
      return `${who} gets its seq`;
    case "ThreadWrites":
      return from.sock === "down" ? `${who} is written to the dead socket` : `${who} is written`;
    case "ThreadEmits":
      return from.sock === "down" ? "a frame gets its seq and is kept for replay" : "a frame gets its seq and is written, in one locked step";
    case "SocketDrops":
      return "the socket drops";
    case "ClientReplays":
      return "the client reconnects and replays from its last seq";
    case "Done":
      return null;
    default:
      return action;
  }
};

export const title = "One session: gateway inbox and generation, TUI busy claim, event seq";

export const state = (v) => (isGateway(v) ? gwState(v) : isClaim(v) ? claimState(v) : seqState(v));

export const group = (v) => (isGateway(v) ? gwGroup(v) : isClaim(v) ? claimGroup(v) : seqGroup(v));

export const colors = { idle: "tan", turn: "blue", egress: "teal", broken: "pink", up: "yellow", down: "orange" };

export const step = (action, from, to) =>
  isGateway(from) ? gwStep(action, from, to) : isClaim(from) ? claimStep(action, from, to) : seqStep(action, from, to);
