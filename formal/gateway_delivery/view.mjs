// statechart view for every spec in formal/gateway_delivery. Each spec has its own
// variables, so the view picks its words by which variables are present:
//   deliveries -> InboundDedupeOld / InboundDedupeNew  (one message id, redelivered)
//   m1         -> OutboundWriteOld / OutboundWriteNew  (one streamed answer, two parts)
//   alive      -> TokenLockOld / TokenLockNew          (two gateways, one bot token)

const has = (v, k) => Object.prototype.hasOwnProperty.call(v, k);
const kind = (v) => (has(v, "deliveries") ? "inbound" : has(v, "m1") ? "outbound" : "lock");

// ── InboundDedupe ──
const message = (v) => {
  const extra = has(v, "waiters") && v.waiters > 1 ? ", two callers waiting on it" : "";
  switch (v.row) {
    case "none": return "not received";
    case "queued": return `queued${extra}`;
    case "started": return `turn running${extra}`;
    case "unknown": return "lost mid-turn, paused";
    default: return v.answers > 1 ? "answered twice" : "answered once";
  }
};
const receiver = (v) => {
  if (!v.swapped) return "first adapter";
  return v.live === "A2" && has(v, "seen") && !v.seen.A2 ? "replacement adapter, X not in its cache" : "replacement adapter";
};
const inboundLabels = {
  AdapterDropsDuplicate: "the adapter's cache drops the redelivery",
  AuthorityAdmitsNewRow: "X arrives and is admitted",
  GatewayAdmitsNewKey: "X arrives and is admitted",
  AuthorityJoinsLiveRow: "the redelivery joins the running row as a second waiter",
  AuthorityDropsSettledRow: "the redelivery hits the settled row and is dropped",
  GatewayDropsKnownKey: "the redelivery hits the stored key and is dropped",
  AuthorityPausesUnknownRow: "the redelivery gets the pause notice",
  DrainStartsTurn: "the turn starts",
  TurnFinishes: "the turn ends and its reply is sent",
  ReconnectReplacesAdapter: "the reconnect watcher installs a new adapter",
  ProcessRestarts: "the gateway restarts",
  Quiet: null,
};

// ── OutboundWrite ──
const parts = (n) => (n === 0 ? "nothing" : n === 1 ? "part 1" : "the whole answer");
const chat = (v) => (v.tail ? `preview shows ${parts(v.m1)}, a second message shows part ${v.tail}${v.tail <= v.m1 ? " again" : ""}` : `preview shows ${parts(v.m1)}`);
const outboundPhase = {
  streaming: "Streaming",
  previewed: "Preview sent",
  stripping: "Final edit failed",
  fallback: "Edits over, tail pending",
  resolvingPreview: "Preview send unknown, reading back",
  resolvingEdit: "Final edit unknown, reading back",
  resolvingTail: "Tail send unknown, reading back",
  delivered: "Answer delivered",
};
const outbound = (v) => {
  const believed = has(v, "believed") ? v.believed : v.known;
  const doubt = v.pc !== "delivered" && believed !== v.m1 ? `, believed ${parts(believed)}` : "";
  return `${outboundPhase[v.pc]}: ${chat(v)}${doubt}`;
};
const outboundStep = (action) => {
  const named = outboundNamed[action];
  if (named !== undefined) return named;
  if (action.startsWith("Preview")) return "the preview send is acked";
  if (action.startsWith("FinalEdit")) return "the final edit is acked";
  if (action.startsWith("StripEdit")) return "the cursor-strip edit lands";
  if (action.startsWith("TailSend")) return "the tail is sent as a new message";
  return action;
};
const outboundNamed = ({
    FinalEditTimesOutButLands: "the final edit times out but landed",
    FinalEditDoesNotLand: "the final edit is refused or lost",
    StripEditDoesNotLand: "the cursor-strip edit fails",
    PreviewSendRefused: "the preview send is refused",
    PreviewSendUnknownLanded: "the preview send times out but landed",
    PreviewSendUnknownLost: "the preview send times out and was lost",
    FinalEditRefused: "the final edit is refused",
    FinalEditUnknownLanded: "the final edit times out but landed",
    FinalEditUnknownLost: "the final edit times out and was lost",
    TailSendRefused: "the tail send is refused",
    TailSendUnknownLanded: "the tail send times out but landed",
    TailSendUnknownLost: "the tail send times out and was lost",
    ReadBackPreview: "read back the preview's key",
    ReadBackEdit: "read back the preview's content",
    ReadBackTail: "read back the tail's key",
    ReadBackTimesOut: "the read-back times out",
    Delivered: null,
});

// ── TokenLock ──
// Parameterized action names reach the view cut at the quote (`CreatesLockFile(\`), so the
// actor is read from which process changed between the two states.
const PROCS = ["P1", "P2"];
const actor = (from, to) =>
  PROCS.find((p) => from.pc[p] !== to.pc[p] || from.alive[p] !== to.alive[p]) ?? null;
const oldProcWords = {
  idle: "starting",
  sawEmpty: "read an empty lock file",
  sawStale: "read a dead owner's record",
  create: "about to create the lock file",
  created: "created the lock file, record not written",
  holds: "serving the token",
  refused: "refused, will retry",
};
const oldLockFile = (v) => {
  if (v.path === 0) return "none";
  const c = v.content[v.path];
  return c === "empty" ? "empty" : `${c}'s record`;
};
const oldLock = (v) =>
  `P1 ${v.alive.P1 ? oldProcWords[v.pc.P1] : "dead"}, P2 ${v.alive.P2 ? oldProcWords[v.pc.P2] : "dead"}, lock file: ${oldLockFile(v)}`;
const newLock = (v) => {
  if (v.flock === "none") {
    const dead = PROCS.find((p) => !v.alive[p]);
    if (!dead) return "Lease free, both gateways starting";
    const other = PROCS.find((p) => p !== dead);
    return v.pc[other] === "refused" ? "Lease free, one gateway dead, the other refused earlier" : "Lease free, one gateway dead, the other starting";
  }
  const holder = v.flock;
  const other = PROCS.find((p) => p !== holder);
  const h = v.pc[holder] === "holds" ? "serving the token" : "writing its record";
  const o = !v.alive[other] ? "the other dead" : v.pc[other] === "refused" ? "the other refused" : "the other starting";
  return `One gateway holds the lease, ${h}, ${o}`;
};
const lockWords = {
  ReadsNoLock: "finds no lock file",
  ReadsEmptyLock: "reads an empty lock file",
  ReadsLiveHolder: "reads a live owner's record",
  ReadsDeadHolder: "reads a dead owner's record",
  UnlinksEmptyLock: "unlinks the lock file",
  TombstonesStaleLock: "renames the lock file to a tombstone",
  CreatesLockFile: "creates the lock file (O_EXCL)",
  CreateFindsLock: "finds the file already created",
  WritesRecord: "writes its record",
  RefusedRetries: "retries",
  Crashes: "dies",
};
const newLockWords = {
  OpensLeaseFile: "a gateway opens the lease file",
  TakesLease: "a gateway takes the flock",
  LeaseBusy: "a gateway finds the flock taken",
  WritesRecord: "the holder writes its record",
  RefusedRetries: "the refused gateway retries",
};
const lockStep = (action, from, to) => {
  const name = action.replace(/\(.*$/, "");
  if (name === "HolderServes") return null;
  if (has(from, "flock")) {
    if (name === "Crashes") {
      const p = actor(from, to);
      return from.flock === p ? "the holder dies, the kernel frees the lease" : "the gateway without the lease dies";
    }
    return newLockWords[name] ?? name;
  }
  const p = actor(from, to);
  return `${p ?? "a gateway"} ${lockWords[name] ?? name}`;
};

export const title = "Gateway delivery at the platform boundary";

export const state = (v) => {
  switch (kind(v)) {
    case "inbound": return { "Message X": message(v), "Receiving adapter": receiver(v) };
    case "outbound": return outbound(v);
    default: return has(v, "flock") ? newLock(v) : oldLock(v);
  }
};

export const step = (action, from, to) => {
  switch (kind(from)) {
    case "inbound": return action in inboundLabels ? inboundLabels[action] : action;
    case "outbound": return outboundStep(action);
    default: return lockStep(action, from, to);
  }
};
