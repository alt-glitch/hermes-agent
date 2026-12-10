// statechart view for the three pm_generation spec pairs, told apart by their variables:
//   UpdateLock{Old,New}: `refusal` (old names the marker `mOwner`, new names the record `rec`);
//   TreeSwitch{Old,New}: `lastRun` (old edits `files` in place, new builds a `sibling`);
//   GenerationGc{Old,New}: `ptr` and `exists`.
const name = (action) => action.replace(/\(.*$/s, "");
const isLock = (v) => v.refusal !== undefined;
const isTree = (v) => v.lastRun !== undefined;

// ---- UpdateLock ----------------------------------------------------------------------------
const marker = (v) => (v.mOwner ?? v.rec);
const lockState = (v) => {
  const p1 = v.pc.p1, p2 = v.pc.p2;
  if (p2 === "holding") return "Second update running";
  if (p2 === "done") return "Second update finished";
  if (p2 === "refused") {
    if (v.refusal === "alive") return "Update running, a second one refused";
    if (v.refusal === "late") return "Updater dead over 20 min, a second update still refused";
    return "Updater dead, a second update refused";
  }
  if (p1 === "idle") return "No update yet";
  if (p1 === "holding") return "Update running";
  if (p1 === "dead") return marker(v) === "p1" ? "Updater killed, its marker left" : "Updater killed";
  return "Update finished";
};
const lockGroup = (v) => (v.refusal === "late" ? "broken" : v.pc.p1 === "holding" || v.pc.p2 === "holding" ? "busy" : "idle");
const lockStep = (action, from, to) => {
  switch (name(action)) {
    case "P1Acquires": return to.mKind === "legacy" ? "an older update writes its breadcrumb" : "you run `hermes update`";
    case "P1Finishes": return "the update finishes";
    case "P1IsKilled": return "the updater is killed";
    case "PidReused": return "its pid number goes to another process";
    case "CeilingPasses": return "20 minutes pass";
    case "P2TriesToAcquire": return to.pc.p2 === "holding" ? "a second `hermes update` takes the lock" : "a second `hermes update` is refused";
    case "P2Retries": return "you try again";
    case "P2Finishes": return "the second update finishes";
    case "BothFinished": return null;
    default: return action;
  }
};

// ---- TreeSwitch ----------------------------------------------------------------------------
const vals = (o) => Object.values(o ?? {});
const treeOld = (v) => v.files !== undefined;
const treeState = (v) => {
  if (v.lastRun === "mixed") return "A launch imported a half-moved tree";
  if (treeOld(v)) {
    const fs = vals(v.files);
    const mixed = new Set(fs).size > 1;
    switch (v.upc) {
      case "idle": return "Checkout at the old version";
      case "moving": return mixed ? "git moving files in place: tree half old, half new" : fs[0] === "pre" ? "Update armed, nothing moved yet" : "Every file moved, HEAD not yet";
      case "moved": return "Files and HEAD at the new version, marker not yet removed";
      case "done": return "Checkout at the new version";
      default: return mixed ? "Updater killed, tree half moved" : `Updater killed, tree whole (${fs[0] === "pre" ? "old" : "new"})`;
    }
  }
  const launch = v.lpc === "started" ? `; a launch imports from the ${v.lroot === "pre" ? "old" : "new"} tree` : "";
  const update = { idle: "Old tree selected", building: "Old tree selected, new tree being built beside it",
    done: "New tree selected", dead: "Updater killed, old tree still selected" }[v.upc];
  return update + launch;
};
const treeGroup = (v) => (v.lastRun === "mixed" ? "broken" : ["moving", "moved", "building"].includes(v.upc) ? "busy" : "idle");
const treeStep = (action, from, to) => {
  switch (name(action)) {
    case "UpdaterArmsMove": return "`hermes update` arms the move";
    case "GitWritesFile": return "git writes a file in place";
    case "GitMovesHead": return "git moves HEAD";
    case "UpdaterRetiresMarker": return "the updater removes its marker";
    case "UpdaterIsKilled": return "the updater is killed";
    case "PidReused": return "its pid number goes to another process";
    case "MarkerAges": return "10 minutes pass";
    case "LaunchRuns": return "Hermes is launched";
    case "UpdaterStartsBuild": return "`hermes update` starts building the new tree";
    case "UpdaterWritesFile": return "a file is written into the new tree";
    case "UpdaterSelects": return "the selection switches to the new tree";
    case "LaunchStarts": return "Hermes is launched";
    case "LaunchImports": return "the launch imports a module";
    default: return action;
  }
};

// ---- GenerationGc --------------------------------------------------------------------------
const gcState = (v) => {
  if (v.stale.length > 0 || Object.keys(v.stale).length > 0) return "gc ran and kept an unused old generation";
  const old = v.exists.g1, neu = v.exists.g2;
  const proc = v.rpc === "running" && v.seen !== v.ptr ? "; a process runs from the old one" : "";
  if (v.upc === "building") return "Building a new generation";
  if (v.ptr === "g2") return (old ? "New generation selected, old one kept" : "New generation selected, old one gone") + proc;
  if (v.upc === "dead") return neu ? "Build killed, partial generation left" : "Build killed, partial generation removed";
  return "Old generation selected";
};
const gcGroup = (v) => (v.stale.length > 0 ? "broken" : v.upc === "building" ? "busy" : "idle");
const gcStep = (action, from, to) => {
  switch (name(action)) {
    case "InstallerStartsBuild": return "an install starts a new generation";
    case "InstallerSelects": return "the install selects it";
    case "InstallerIsKilled": return "the install is killed";
    case "GraceElapses": return "a day passes";
    case "ProcessBootsLocked": case "ProcessReadsUnlocked": case "ProcessLeases": case "ProcessRereads":
      return "a process starts and leases its generation";
    case "ProcessExits": return "the process exits";
    case "GcRuns": return "`hermes pm gc` runs";
    default: return action;
  }
};

export const title = "pm: update lock, code tree switch, generation gc";
export const state = (v) => (isLock(v) ? lockState(v) : isTree(v) ? treeState(v) : gcState(v));
export const group = (v) => (isLock(v) ? lockGroup(v) : isTree(v) ? treeGroup(v) : gcGroup(v));
export const colors = { idle: "tan", busy: "blue", broken: "pink" };
export const step = (action, from, to) =>
  isLock(from) ? lockStep(action, from, to) : isTree(from) ? treeStep(action, from, to) : gcStep(action, from, to);
