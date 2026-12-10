// statechart view for RestartObligation{Old,New}: one bare gateway G that `hermes update` asks to
// drain at its commit point. The old spec names the paused-gateway record `rec`, the new one names
// the ledger entry `led`. Three regions: the update, the gateway, and who owes G a restart.
const name = (action) => action.replace(/\(.*$/s, "");
const isNew = (v) => v.led !== undefined;

// "start" and "recorded" share a label (the record step shows in the third region), and so do
// "paused" and "unpaused" (whether G is gone shows in the gateway region).
const UPDATE = {
  start: "Before the drain request",
  recorded: "Before the drain request",
  waiting: "Waiting for G to drain",
  paused: "Drain over, update goes on",
  unpaused: "Drain over, update goes on",
  armed: "Host restart obligation armed",
  moved: "Checkout moved to the new code",
  done: "Update finished",
  dead: "Updater killed",
};

const gateway = (v) => {
  if (v.gInc === 1) return v.gCode === v.disk ? "G back, on the code on disk" : "G back, on stale code";
  // A relaunch watcher shows in the third region (old) or is not an owner at all (new).
  if (!v.gAlive) return "G stopped";
  if (v.gPending) return "G draining (exits once idle)";
  return "G serving";
};

const live = (v) => !["done", "dead"].includes(v.upd);

const owesOld = (v) => {
  const holders = [];
  if (v.rec) holders.push("the pause record");
  if (live(v) && v.mem) holders.push("the updater's memory");
  if (v.host) holders.push("the host obligation");
  if (v.watch) holders.push("a relaunch watcher");
  if (!v.asked) return holders.length ? `Nothing asked yet (${holders.join(" + ")} ready)` : "Nothing asked yet";
  if (v.gInc === 1 && v.gCode === v.disk) return holders.length ? `G back (${holders.join(" + ")} not cleared yet)` : "G back, nothing owed";
  return holders.length ? `Owed by ${holders.join(" + ")}` : "Owed by nothing";
};

const LEDGER = {
  none: "No entry",
  intent: "Intent written, G not asked yet",
  owes: "G owed in the ledger",
  void: "Intent voided (G never accepted)",
  done: "Discharged by G's successor",
};

export const title = "One bare gateway, one hermes update, one updater kill";

export const state = (v) =>
  isNew(v)
    ? { Update: UPDATE[v.upd], Gateway: gateway(v), Ledger: LEDGER[v.led] }
    : { Update: UPDATE[v.upd], Gateway: gateway(v), "Who owes G": owesOld(v) };

export const group = (v) => {
  if (v.cleared) return "broken";
  if (v.upd === "dead") return "killed";
  if (["moved", "done"].includes(v.upd)) return "after";
  return "before";
};

export const colors = { before: "blue", after: "teal", killed: "orange", broken: "pink" };

// Every relauncher produces the same gateway transition: one arrow.
const RELAUNCH = "G is relaunched (completion, watcher or next launch)";

export const step = (action, from, to) => {
  switch (name(action)) {
    case "UpdaterRecordsPause": return "the update writes the pause record naming G";
    case "UpdaterRecordsObligation": return "the update appends G's intent to the ledger";
    case "UpdaterAsksGatewayToDrain": return isNew(to) ? "G accepts the drain request (accepted row)" : "the update asks G to drain; G accepts";
    case "GatewayGoesIdleAndExits": return "G finishes its turns and exits 75";
    case "UpdaterSeesGatewayExit": return isNew(to) ? "the drain ends (G gone, or the wait runs out)" : "the update sees G gone";
    case "DrainBudgetRunsOut": return isNew(to) ? "the drain ends (G gone, or the wait runs out)" : "the drain wait runs out with G busy; the record is retired";
    case "UpdaterArmsCommit": return "the update arms the host restart obligation";
    case "UpdaterMovesCheckout": return "git moves the checkout";
    case "CompletionResumesPausedGateway": return RELAUNCH;
    case "CompletionRelaunchesGateway": return RELAUNCH;
    case "CompletionArmsWatcher": return "the completion arms a relaunch watcher";
    case "UpdaterFinishes": return isNew(to) ? "the update finishes" : (to.watch && !from.watch ? "the fleet restart arms a relaunch watcher" : "the update finishes");
    case "WatcherRelaunchesGateway": return RELAUNCH;
    case "HostObligationDischarged": return "the fleet check clears the host obligation";
    case "LedgerRecordsSuccessor": return "G's successor is recorded";
    case "UpdaterIsKilled": return "the updater is killed";
    case "LaunchResumesPausedGateway": return RELAUNCH;
    case "LaunchRelaunchesOwedGateway": return RELAUNCH;
    case "LaunchDropsUnaskedGateway": return "the next launch drops the record (G never asked)";
    case "LaunchVoidsUnacceptedIntent": return "the next launch voids the intent";
    case "Finished": return null;
    default: return action;
  }
};
