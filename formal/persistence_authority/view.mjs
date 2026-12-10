// statechart view for every spec in formal/persistence_authority. Each spec has its own
// variables, so the view picks its words by which variables are present:
//   idx      -> FtsSyncOld / FtsSyncNew   (trigram index vs its projection)
//   ledger   -> RepairOld / RepairNew     (cross-restart repair budget)
//   stamped  -> MigrationOld / MigrationNew (data backfills vs schema_version)
//   sibling  -> WriterOld / WriterNew     (two processes on one state.db)

const set = (s) => (Array.isArray(s) ? s : Object.values(s ?? {}));

// ── FtsSync ──
const fts = (v) => {
  if (!v.attached) return "FTS detached, search scans canonical rows";
  const live = set(v.live), idx = set(v.idx);
  const hits = idx.filter((r) => live.includes(r));
  const proj = v.inScope ? live : [];
  const scope = v.inScope ? "Session in search scope" : "Session out of search scope";
  const missing = proj.some((r) => !hits.includes(r));
  const extra = hits.some((r) => !proj.includes(r));
  if (missing) return `${scope}, index misses its rows`;
  if (extra) return `${scope}, index still serves its rows`;
  if (idx.some((r) => !live.includes(r))) return `${scope}, index holds a deleted row`;
  return live.length ? `${scope}, index in step` : `${scope}, no messages`;
};
const ftsStep = (action, from, to) => {
  if (action.startsWith("MessageAppended")) return "a message is appended";
  if (action.startsWith("MessageDeleted"))
    return from.attached && !to.attached ? "a delete trips index corruption, FTS detached" : "a message is deleted";
  if (action === "SessionScopeChanged")
    return from.attached && !to.attached ? "the session update trips index corruption" : "the session's source or delegate marker changes";
  return null;
};

// ── Repair ──
const ledgerWords = (v) =>
  v.ledger === "absent" ? "empty" : v.ledger === "torn" ? "torn" : `${v.count} failure${v.count === 1 ? "" : "s"}`;
const repairPc = {
  down: "No process",
  checking: "Process found the store damaged",
  claimed: "Attempt claimed",
  surgery: "Repair surgery running",
  recording: "Recording the failure",
  refused: "Repair refused, budget spent",
};
const repair = (v) => `${repairPc[v.pc]}, ledger ${ledgerWords(v)}, ${v.attempts} surgeries run`;
const repairStep = (action, from, to) =>
  ({
    ProcessOpensDamagedStore: "a process starts and finds state.db damaged",
    LedgerSaysExhausted: "the ledger says the budget is spent",
    AttemptClaimed: "the attempt is claimed (atomic write)",
    RepairStarts: "backup, scratch copy, strategies start",
    StrategiesFail: "every strategy fails",
    LedgerWritten: "write_text records the failure",
    CrashDuringSurgery: "the process dies mid-surgery",
    CrashMidLedgerWrite: to.ledger === "torn" ? "the process dies mid write_text, ledger torn" : "the process dies during the claim's write",
    StaysRefused: null,
  })[action] ?? null;

// ── Migration ──
const doneCount = (v) => Object.values(v.done ?? {}).filter(Boolean).length;
const migration = (v) => {
  const n = Object.keys(v.done ?? {}).length;
  const k = doneCount(v);
  if (v.pc === "closed")
    return v.stamped
      ? k === n ? "Stamped current, every backfill done" : "Stamped current, a backfill never ran"
      : `Not stamped, ${k} of ${n} backfills done`;
  if (v.pc === "stamping") return `Open about to stamp, ${k} of ${n} done`;
  return `Open running backfill ${v.next}, ${k} of ${n} done`;
};
const migrationStep = (action, from, to) =>
  ({
    StoreOpens: from.stamped ? null : "a process opens the store",
    BackfillCommits: "the backfill commits",
    BackfillAlreadyDone: "its done-marker exists, skipped",
    BackfillFaultSwallowed: to.pc === "closed" ? "crash, busy or disk full: this open stops" : "disk full: logged at DEBUG, chain goes on",
    BackfillLockRaised: "crash, busy or disk full: this open stops",
    ProcessCrashes: "crash, busy or disk full: this open stops",
    VersionStamped: "schema_version is stamped",
  })[action] ?? null;

// ── Writer ──
const siblingWords = { idle: "idle", write: "holding the write lock", exclusive: "holding an exclusive lock" };
const usageWords = (v) =>
  v.usage === "queued" ? (v.wTries > 0 ? "queued, writer retrying" : "queued (accepted)") :
  ({ none: "not sent", committed: "committed", dropped: "dropped" })[v.usage];
const searchWords = (v) =>
  v.search === "asked" ? (v.rTries > 0 ? "waiting on the lock" : "asked") :
  ({ none: "not asked", rows: "returned the rows", empty: "returned nothing", busy: "raised StoreBusy" })[v.search];
const writer = (v) => ({ "Other process": siblingWords[v.sibling], "Usage delta": usageWords(v), Search: searchWords(v) });
const writerStep = (action, from, to) =>
  ({
    SiblingTakesWriteLock: "it takes the write lock",
    SiblingTakesExclusiveLock: "it takes an exclusive lock",
    SiblingReleases: "it releases",
    CallerQueuesUsage: "an API call's usage is queued",
    WriterCommits: "the writer commits",
    WriterHitsBusy: "BEGIN IMMEDIATE is busy, retry",
    WriterGivesUp: to.usage === "dropped" ? "patience spent, delta dropped" : "patience spent, backs off, stays queued",
    CallerSearches: "the user searches",
    SearchReads: "the read runs",
    SearchHitsBusy: "the read waits on the lock",
    SearchGivesUp: to.search === "empty" ? "lock timeout read as no matches" : "lock timeout raises StoreBusy",
  })[action] ?? null;

const kind = (v) => ("idx" in v ? "fts" : "ledger" in v ? "repair" : "stamped" in v ? "migration" : "writer");

export const title = "state.db persistence authority";

export const state = (v) => ({ fts, repair, migration, writer })[kind(v)](v);

export const step = (action, from, to) =>
  ({ fts: ftsStep, repair: repairStep, migration: migrationStep, writer: writerStep })[kind(from)](action, from, to);
