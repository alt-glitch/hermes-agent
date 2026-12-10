// statechart view for ProfileLifecycleOld / ProfileLifecycleNew: one region for the
// profile's life as `hermes profile` sees it, one for the long-lived writer.
const live = (v) => v.gen > 0 && !v.erased && v.dpc === "idle" && v.tomb === "none" && v.home === "present";

const profile = (v) => {
  if (v.erased && v.home === "present") return "deleted, yet the home exists again";
  if (v.cpc === "locked") return "being created";
  if (v.cpc === "cleared") return v.home === "present" ? "being created, a stray home appeared" : "being created";
  if (v.dpc !== "idle") return "being deleted";
  if (live(v)) return v.files.length > 1 ? "live, holding a dead life's data" : "live";
  if (v.gen === 0) return "never created";
  if (v.home === "present") return "a home with no live profile";
  return "deleted";
};

const writer = (v) => {
  if (v.wgen === 0) return "no home bound";
  if (v.wpc === "open") return "writing";
  if (v.wpc === "refused") return "refused as stale";
  return v.wgen === v.gen && live(v) ? "bound to the current life" : "bound to an ended life";
};

export const title = "One named profile home and a long-lived writer";

export const state = (v) => ({ Profile: profile(v), Writer: writer(v) });

const labels = {
  CreateClearsTombstone: "create clears the tombstone",
  CreateLocks: "create takes the profile lock",
  CreatePublishes: "create publishes the staged home",
  WriterBindsHome: "a process binds the live home",
  DeleteTombstones: "delete writes the tombstone",
  DeleteRemovesTree: "delete removes the tree",
  DeleteRecordsFinished: "delete records it finished",
  RawWriterMkdirs: "a raw writer mkdirs its subdir and writes",
  GuardedWriterWrites: "a guarded writer writes",
  WriterWritesData: "the write lands, lock released",
};

export const step = (action, from, to) => {
  if (action === "WriterOpensHandle")
    return to.wpc === "refused" ? "the handle is refused as stale" : "writer opens a file through its handle";
  return labels[action] ?? action;
};
