// statechart view for CronOccurrenceOld / CronOccurrenceNew: the 12:00 occurrence of one
// hourly job, as the run history and the store show it. One clock unit is five minutes.
const TTL = 1; // lease TTL in clock units, as in every cfg

const isOld = (v) => "next" in v;
const disps = (v) => Object.values(v.disp);
const dead = (v, h) => h[1] !== "nobody" && (!v.alive[h[1]] || v.inc[h[1]] !== h[2]);

function oldState(v) {
  const runs = v.runs[0];
  if (runs >= 2) return "12:00 has started twice";
  const d = disps(v);
  const running = d.some((x) => x.ph === "running");
  const waiting = d.some((x) => x.ph === "queued" || x.ph === "claimed");
  let s;
  if (running) s = "12:00 running";
  else if (runs === 1) s = "12:00 ran once";
  else if (waiting) s = "12:00 dispatched, not started";
  else s = "12:00 due, not dispatched";
  if (d.some((x) => x.lost && x.ph !== "idle")) s += ", its slot re-taken by another ticker";
  if (v.next[2] !== undefined && runs >= 1 && v.next[2] <= v.now) s += " (the twin record still says 12:00)";
  return s;
}

function newState(v) {
  const r = v.row[0];
  const fenced = disps(v).some((x) => x.lost && x.ph === "queued");
  const lapsed = dead(v, r.holder) || v.now >= r.renewed + TTL;
  switch (r.st) {
    case "none": return "12:00 not claimed";
    case "claimed":
      if (fenced) return "12:00 re-claimed, the first worker fenced out";
      return lapsed ? "12:00 claimed, lease lapsed (holder dead or silent)" : "12:00 claimed, worker queued";
    case "running": return lapsed ? "12:00 running, lease lapsed" : "12:00 running";
    case "done": return "12:00 done";
    default: return "12:00 outcome unknown, never re-run";
  }
}

export const title = "The 12:00 occurrence of one hourly cron job";
export const state = (v) => (isOld(v) ? oldState(v) : newState(v));
export const group = (v) => {
  if (isOld(v)) return v.runs[0] >= 2 ? "broken" : v.runs[0] === 1 ? "ran" : "pending";
  const st = v.row[0].st;
  return st === "none" || st === "claimed" ? "pending" : st === "running" ? "ran" : "settled";
};
export const colors = { pending: "blue", ran: "teal", settled: "tan", broken: "pink" };

const oldLabels = {
  TickAdvances: "the tick moves next_run_at on every record",
  TickSubmits: "the tick queues the job (running set)",
  ProviderFires: "the external provider fires",
  SweepVisits: "the misfire sweep fires an overdue record",
  RunFinishes: "the run finishes (mark_job_run)",
  ProcessCrashes: "a process crashes",
  ProcessRestarts: "it restarts",
  ClockTicks: "five minutes pass",
};
const newLabels = {
  DispatcherClaims: "a dispatcher inserts the (job, 12:00) row",
  DispatcherReclaims: "another dispatcher reclaims the lapsed lease (token + 1)",
  LeaseRenews: "the holder renews its lease",
  WorkerStarts: "the worker's start matches its token",
  StaleWorkerStops: "the fenced worker's start matches no row and it stops",
  SilentRunSettled: "the silent run is settled unknown",
  ProcessCrashes: "the holder's process dies",
  ProcessRestarts: "it restarts with a new ProcessId",
  ClockTicks: "five minutes pass",
};

export const step = (action, from, to) => {
  const a = action.replace(/\(.*$/, "");
  if (a === "TimeBoundReached" || a === "RunHeartbeats") return null;
  if (isOld(from)) {
    if (a === "TickScans") {
      return from.next[1] > from.now && to.next[1] <= to.now
        ? "a ticker restores a pending slot it judges abandoned"
        : "a ticker's due scan stamps the pending slot";
    }
    if (a === "WorkerClaims") {
      return disps(to).some((x) => x.ph === "claimed") ? "the queued worker wins the fire claim" : "the queued worker loses the fire claim";
    }
    if (a === "RunStarts") return to.runs[0] > from.runs[0] ? "run_job starts" : "the claim is gone; the run is dropped";
    return oldLabels[a] ?? a;
  }
  if (a === "RunFinishes") return to.row[0].st === "done" ? "the run finishes (write matches its token)" : "the fenced run's result is discarded";
  return newLabels[a] ?? a;
};
