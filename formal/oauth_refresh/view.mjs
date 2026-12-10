// statechart view for every spec in formal/oauth_refresh. The view picks its words by
// which variables are present:
//   single -> OAuthRefreshOld (two copies of one grant in auth.json)
//   grant  -> OAuthRefreshNew (one grant store with an intent record)
//   store  -> PoolStatusOld (store.at) / PoolStatusNew (store.ver)

const has = (v, k) => Object.prototype.hasOwnProperty.call(v, k);
const kind = (v) => (has(v, "single") ? "oauthOld" : has(v, "grant") ? "oauthNew" : "pool");
const procs = ["A", "B"];
const holder = (v) => (v.lock === "none" ? null : v.lock);
const doublePost = (v) => Object.values(v.posts).some((n) => n >= 2);

// ── OAuth, old design ──
const oldStore = (v) => {
  if (v.relogin) return "store says sign in again";
  if (v.single === v.live && v.row === v.live) return "store holds the live pair";
  if (v.row === v.live) return "pool row live, singleton spent";
  return "store holds a spent pair";
};
const oldActivity = (v) => {
  const p = holder(v);
  if (p === null) return null;
  const stage = { locked: "re-read under the flock", posted: "POST answered, nothing committed", rowSaved: "row saved, singleton not yet" }[v.pc[p]];
  return `${p}: ${stage}`;
};
const oauthOldState = (v) => {
  const parts = [oldActivity(v) ?? oldStore(v)];
  if (doublePost(v)) parts.push("a spent token was POSTed again");
  return parts.join("; ");
};

// ── OAuth, new design ──
const oauthNewState = (v) => {
  const p = holder(v);
  if (p !== null) {
    return { intent: "lock held, intent on file, POST next", posted: "lock held, POST answered, commit next", foundIntent: "lock held, an intent left by a dead holder found" }[v.pc[p]];
  }
  if (v.relogin) return "store says sign in again";
  if (v.pending) return "holder died: intent left on file";
  return "store holds the live pair";
};

// ── Pool status ──
const poolState = (v) => {
  const s = v.store.present ? `auth.json: e1 ${v.store.status}` : "auth.json: e1 removed";
  const wanted = v.removed ? "removed" : v.last;
  const got = v.store.present ? v.store.status : "removed";
  if (wanted !== got) return `${s}, though the last action was ${v.removed ? "a remove" : v.last === "ok" ? "a reset" : "a mark"}`;
  return s;
};

export const title = "Rotating OAuth grant and pool status across processes";
export const state = (v) => ({ oauthOld: oauthOldState, oauthNew: oauthNewState, pool: poolState })[kind(v)](v);

const oauthLabels = {
  ChatPathLocksAndRereads: (p) => `${p}'s chat path takes the flock and re-reads the singleton`,
  PoolPathLocksAndRereads: (p) => `${p}'s pool takes the flock and re-reads the row`,
  PoolLoadReseedsRow: () => "a fresh load_pool copies the singleton over the row",
  ChatPathCommits: (p) => `${p} saves singleton and row in one write`,
  PoolPathSavesRow: (p) => `${p} saves the pool row`,
  PoolPathSyncsSingleton: (p) => `${p} syncs the singleton and releases`,
  RefreshRejected: (p) => `the endpoint refuses ${p}'s token`,
  ProcessCrashes: (p) => `${p} dies holding the lock`,
  LocksAndWritesIntent: (p) => `${p} takes the lock and writes the intent`,
  LocksAndFindsIntent: (p) => `${p} takes the lock and finds an intent`,
  DeclaresSignInAgain: (p) => `${p} records "sign in again", no POST`,
  Commits: (p) => `${p} writes the new pair, clears the intent`,
};
const poolLabels = {
  MarksExhausted: (p) => `${p} marks e1 exhausted (402)`,
  ResetsStatus: (p) => `${p} resets e1`,
  Removes: (p) => `${p} removes e1`,
  Reloads: (p) => `${p} reloads its pool`,
};

const actor = (from, to) => {
  // the process whose pc, mem or view changed (Finished/Idle have none)
  for (const p of procs) {
    if (has(from, "pc") && from.pc[p] !== to.pc[p]) return p;
    if (has(from, "mem") && JSON.stringify(from.mem[p]) !== JSON.stringify(to.mem[p])) return p;
    if (has(from, "view") && JSON.stringify(from.view[p]) !== JSON.stringify(to.view[p])) return p;
  }
  if (has(from, "lock") && from.lock !== to.lock) return from.lock !== "none" ? from.lock : to.lock;
  return "a process";
};

// New-design charts drop process names: the two processes behave alike there.
const isNew = (v) => kind(v) === "oauthNew" || (kind(v) === "pool" && has(v.store, "ver"));

// Parameterized action names reach the view cut at the quote (`Posts(\`): keep the name.
export const step = (fullAction, from, to) => {
  const action = fullAction.split("(")[0];
  if (action === "Finished" || action === "Idle") return null;
  const p = isNew(from) ? "a process" : actor(from, to);
  if (action === "Posts") {
    return to.live > from.live ? `${p} POSTs the live token; the server rotates` : `${p} POSTs a spent token; the server refuses`;
  }
  const table = kind(from) === "pool" ? poolLabels : oauthLabels;
  return table[action] ? table[action](p) : action;
};
