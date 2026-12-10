"""Replay CronOccurrenceOld's counterexamples on the real baseline cron code (770108ef16).

  V=<baseline venv>/bin
  BENCH_HOME=/home/dev/workspaces/_refs/tmp/formal/cron_occurrence/home-$RANDOM \
    /home/dev/workspaces/_refs/b.sh $V/python formal/cron_occurrence/replay_old.py

Each case runs in its own child process (this file with --role) on its own HERMES_HOME under
BENCH_HOME, importing the real cron.jobs, cron.scheduler, cron.scheduler_tick and
cron.scheduler_provider. Patched, true externals only:
  - the clock: hermes_time.now and every cron module's `_hermes_now` alias return a fake instant;
  - the agent turn: cron.scheduler.run_job (provider HTTP) records the run start (job id, scheduled
    instant, pid) and returns a canned success. Everything around it is real: the fire-claim
    heartbeat, claim_dispatch, the claimed->running ledger CAS, local delivery, mark_job_run,
    finish_execution;
  - case 2 only, the two points where the model splits a step: ticker A's pool worker is held
    before _process_due_job (its dispatch waits in the pool, as behind a long job with
    cron.max_parallel_jobs: 1), and ticker B's tick is held before advance_next_runs.
Ticker B is a second real process (--role ticker-b) with its own pid, running set and module state.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve()
JOB_AT = "2026-06-01T12:00:00+00:00"


# ----------------------------------------------------------------------------------------------
# Child side: real baseline imports, fake clock, stub agent turn.

def child_setup(start_iso):
    import logging
    from datetime import datetime

    home = Path(os.environ["HERMES_HOME"])
    home.mkdir(parents=True, exist_ok=True)

    class Show(logging.Handler):
        def emit(self, record):
            if record.levelno >= logging.WARNING and record.name in ("cron.jobs", "cron.scheduler_provider"):
                print(f"        log {record.name}: {record.getMessage()[:150]}", flush=True)

    root = logging.getLogger()
    root.handlers = [Show()]
    root.setLevel(logging.WARNING)

    import hermes_time
    clock = [datetime.fromisoformat(start_iso)]
    hermes_time.now = lambda: clock[0]
    import cron.jobs as jobs
    import cron.scheduler as sched
    import cron.scheduler_tick as tick_mod
    for name, mod in list(sys.modules.items()):
        if name.startswith("cron.") and hasattr(mod, "_hermes_now"):
            mod._hermes_now = hermes_time.now

    runs_log = home / "replay-runs.jsonl"
    role = os.environ.get("REPLAY_ROLE", "?")

    def stub_run_job(job, **_kw):
        entry = {"role": role, "pid": os.getpid(), "at": clock[0].strftime("%H:%M:%S"),
                 "scheduled_instant": job.get("_scheduled_instant")}
        with runs_log.open("a") as f:
            f.write(json.dumps(entry) + "\n")
        print(f"        run_job starts in {role} (pid {os.getpid()}) at {entry['at']}, "
              f"execution scheduled_instant={entry['scheduled_instant']}", flush=True)
        return True, "# replay\n\nok", "ok", None

    sched.run_job = stub_run_job
    return home, clock, jobs, sched, tick_mod, runs_log


def hourly_job(jobs, name):
    job = jobs.create_job("summarise the inbox", "every 60m", name=name, deliver="local")
    jobs.update_job(job["id"], {"next_run_at": JOB_AT})
    return jobs.get_job(job["id"])


def records(jobs):
    return [{k: r.get(k) for k in ("next_run_at", "fire_claim", "pending_slot")} for r in jobs.load_jobs()]


def short(stamp):
    if not isinstance(stamp, dict):
        return stamp
    pid = str(stamp.get("by", "")).split(":")[1:2]  # host:pid[:token]; the host name is not shown
    return {k: (v if k != "by" else f"host:{pid[0] if pid else '?'}") for k, v in stamp.items()}


def completed_rows(job_id):
    from cron.executions import _transaction
    with _transaction() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT source, pid, status, scheduled_instant FROM executions WHERE job_id=? "
            "ORDER BY claimed_at, id", (job_id,)).fetchall()]


def role_twin():
    """Case 1: a duplicate record under an external provider (CronOccurrenceOld.cfg)."""
    import threading
    from datetime import timedelta
    home, clock, jobs, sched, _tick, runs_log = child_setup("2026-06-01T12:00:05+00:00")
    from cron.scheduler_provider import CronScheduler, fire_overdue_jobs

    class ExternalProvider(CronScheduler):
        """A minimal external provider: the base class's real claim_fire / fire_claimed."""
        name = "replay-external"

        def start(self, stop_event, **_kw):
            return None

    provider = ExternalProvider()
    job = hourly_job(jobs, "dup")
    jobs_file = jobs._current_cron_store().jobs_file
    rec = jobs.load_jobs()[0]
    jobs_file.write_text(json.dumps({"jobs": [rec, dict(rec)]}))
    print(f"  0. jobs.json holds two records with id {job['id']} (an hourly job), both next_run_at "
          f"12:00: {[r['next_run_at'] for r in records(jobs)]}")
    clock[0] += timedelta(minutes=5)
    print("  1. five minutes pass (12:05:05)")
    clock[0] += timedelta(minutes=5)
    print("  2. five minutes pass (12:10:05)")
    claimed = provider.claim_fire(job["id"])
    print(f"  3. the external provider fires: claim_fire -> claimed={claimed is not None}, "
          f"_scheduled_instant={claimed and claimed.get('_scheduled_instant')}; records now "
          f"{[r['next_run_at'] for r in records(jobs)]}")
    print("  4. run_job starts (fire_claimed -> run_one_job):")
    provider.fire_claimed(claimed)
    print(f"  5. the run finishes: mark_job_run cleared record 1's fire_claim; records "
          f"{[(r['next_run_at'], r['fire_claim']) for r in records(jobs)]}")
    print("  6. the misfire sweep (fire_overdue_jobs, every 5th housekeeping tick) visits every record:")
    fired = fire_overdue_jobs(provider)
    print("  7. run_job starts:")
    for t in threading.enumerate():
        if t.name.startswith("cron-misfire"):
            t.join(timeout=30)
    print(f"     sweep fired {fired}; records {[r['next_run_at'] for r in records(jobs)]}")
    clock[0] += timedelta(minutes=5)
    print("  (beyond the trace) the next pass at 12:15:05 fires the twin again:")
    fired2 = fire_overdue_jobs(provider)
    for t in threading.enumerate():
        if t.name.startswith("cron-misfire"):
            t.join(timeout=30)
    runs = [json.loads(line) for line in runs_log.read_text().splitlines()]
    print(f"     sweep fired {fired2}; runs started for the one 12:00 occurrence: "
          f"{[(r['at'], r['scheduled_instant']) for r in runs]}")
    rows = completed_rows(job["id"])
    print(f"     executions ledger: {[(r['source'], r['status'], r['scheduled_instant']) for r in rows]}")
    ok = len(runs) >= 2 and records(jobs)[1]["next_run_at"] == JOB_AT
    print(f"VERDICT OneRunPerOccurrence {'REPRODUCED' if ok else 'NOT_REPRODUCED'} "
          f"twin record: {len(runs)} runs between 12:00 and 13:00 of an hourly job")


def role_control():
    """Control: the same twin under ONE built-in ticker (CronOccurrenceOld_TwinTick.cfg, pass)."""
    from datetime import timedelta
    home, clock, jobs, sched, tick_mod, runs_log = child_setup("2026-06-01T12:00:05+00:00")
    job = hourly_job(jobs, "dup")
    rec = jobs.load_jobs()[0]
    jobs._current_cron_store().jobs_file.write_text(json.dumps({"jobs": [rec, dict(rec)]}))
    for _ in range(16):  # one tick a minute, 12:00:05 .. 12:15:05
        tick_mod.tick(verbose=False, sync=True)
        clock[0] += timedelta(minutes=1)
    runs = runs_log.read_text().splitlines() if runs_log.exists() else []
    print(f"  built-in tick() every minute 12:00..12:15 on the twin records: {len(runs)} run "
          f"(try_register_running_job skips the twin, advance_next_runs moves both records: "
          f"{[r['next_run_at'] for r in records(jobs)]})")
    print(f"VERDICT control {'HOLDS' if len(runs) == 1 else 'DIFFERS'} twin under one built-in ticker")


def role_ticker_a():
    """Case 2, process A (CronOccurrenceOld_Reclaim.cfg / _ReclaimDouble.cfg)."""
    import threading
    import time
    from datetime import timedelta
    home, clock, jobs, sched, tick_mod, runs_log = child_setup("2026-06-01T12:00:05+00:00")
    job = hourly_job(jobs, "hourly")
    jid = job["id"]
    print(f"  0. one hourly job {jid}, next_run_at 12:00; two tickers share this HERMES_HOME")

    worker_go = threading.Event()
    real_process = sched._process_due_job
    real_claim = sched.claim_job_for_fire
    real_get_due = sched.get_due_jobs
    real_advance = sched.advance_next_runs

    def held_process(j, adapters, loop, verbose):
        worker_go.wait(timeout=120)  # the queued pool worker has not started yet
        return real_process(j, adapters, loop, verbose)

    def seen_claim(job_id, **kw):
        res = real_claim(job_id, **kw)
        print(f"  6. WorkerClaims(A): A's pool worker starts; claim_job_for_fire -> "
              f"{'won' if res else 'lost'}; fire_claim={short(records(jobs)[0]['fire_claim'])}", flush=True)
        return res

    def seen_get_due():
        due = real_get_due()
        print(f"  1. TickScans(A): get_due_jobs -> due {[d['id'] for d in due]}; "
              f"pending_slot={short(records(jobs)[0]['pending_slot'])}", flush=True)
        return due

    def seen_advance(ids):
        n = real_advance(ids)
        print(f"  2. TickAdvances(A): advance_next_runs -> next_run_at={records(jobs)[0]['next_run_at']}", flush=True)
        return n

    sched._process_due_job, sched.claim_job_for_fire = held_process, seen_claim
    sched.get_due_jobs, sched.advance_next_runs = seen_get_due, seen_advance
    tick_mod.tick(verbose=False, sync=False)  # the gateway ticker's call
    print(f"  3. TickSubmits(A): _submit_with_guard put {jid} in A's running set "
          f"(is_job_running={sched.is_job_running(jid)}) and queued it; A's worker waits in the pool")
    clock[0] += timedelta(minutes=6)
    print("  4. six minutes pass (12:06:05): A's pending_slot stamp is older than "
          "FIRE_CLAIM_TTL_SECONDS=300; A is alive, its run still queued")

    env = dict(os.environ, REPLAY_ROLE="ticker-b")
    b = subprocess.Popen([sys.executable, str(HERE), "--role", "ticker-b"], env=env,
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    for line in b.stdout:
        if line.startswith("PAUSED"):
            break
        print(line, end="", flush=True)
    restored = records(jobs)[0]
    lost = isinstance(restored.get("pending_slot"), dict) and \
        str(restored["pending_slot"].get("by", "")).split(":")[1:2] != [str(os.getpid())]
    print(f"     store after B's scan: next_run_at={restored['next_run_at']}, "
          f"pending_slot={short(restored['pending_slot'])} (A's slot taken: {lost})")

    worker_go.set()
    deadline = time.monotonic() + 60
    while sched.is_job_running(jid) and time.monotonic() < deadline:
        time.sleep(0.05)
    a_runs = [json.loads(x) for x in runs_log.read_text().splitlines()] if runs_log.exists() else []
    print(f"  7. RunStarts(A) happened above; 8. RunFinishes(A): mark_job_run -> "
          f"{[(r['next_run_at'], r['fire_claim']) for r in records(jobs)]}")
    a_ran_after_loss = lost and any(r["role"] == "ticker-a" for r in a_runs)
    print(f"VERDICT ReclaimedOwnerNeverRuns {'REPRODUCED' if a_ran_after_loss else 'NOT_REPRODUCED'} "
          f"A's queued dispatch ran after B's scan took its pending slot", flush=True)

    b.stdin.write("go\n")
    b.stdin.flush()
    for line in b.stdout:
        print(line, end="", flush=True)
    b.wait(timeout=120)
    runs = [json.loads(x) for x in runs_log.read_text().splitlines()]
    noon = [r for r in runs if r["scheduled_instant"] == JOB_AT]
    rows = [r for r in completed_rows(jid) if r["status"] == "completed"]
    print(f"     runs started: {[(r['role'], r['at'], r['scheduled_instant']) for r in runs]}")
    print(f"     executions ledger, completed rows: {[(r['pid'], r['scheduled_instant']) for r in rows]}")
    print(f"VERDICT OneRunPerOccurrence {'REPRODUCED' if len(noon) >= 2 else 'NOT_REPRODUCED'} "
          f"pending-slot reclaim: {len(noon)} runs of the 12:00 occurrence")


def role_ticker_b():
    """Case 2, process B: a second ticker on the same store, held before advance_next_runs."""
    home, clock, jobs, sched, tick_mod, runs_log = child_setup("2026-06-01T12:06:05+00:00")
    real_get_due = sched.get_due_jobs
    real_advance = sched.advance_next_runs
    real_claim = sched.claim_job_for_fire

    def seen_get_due():
        due = real_get_due()
        print(f"  5. TickScans(B): get_due_jobs in B (pid {os.getpid()}) -> due {[d['id'] for d in due]}, "
              f"snapshot _scheduled_instant={[d.get('_scheduled_instant') for d in due]}", flush=True)
        return due

    def paused_advance(ids):
        print("PAUSED", flush=True)
        sys.stdin.readline()
        n = real_advance(ids)
        print(f"  9. TickAdvances(B): advance_next_runs -> next_run_at={records(jobs)[0]['next_run_at']}", flush=True)
        print(" 10. TickSubmits(B): _submit_with_guard queues it in B's own running set", flush=True)
        return n

    def seen_claim(job_id, **kw):
        res = real_claim(job_id, **kw)
        print(f" 11. WorkerClaims(B): claim_job_for_fire -> {'won' if res else 'lost'} (A's claim was "
              f"cleared by A's mark_job_run; record instant is now in the future, so no "
              f"completed_occurrence check)", flush=True)
        if res:
            print(" 12. RunStarts(B):", flush=True)
        return res

    sched.get_due_jobs, sched.advance_next_runs, sched.claim_job_for_fire = seen_get_due, paused_advance, seen_claim
    tick_mod.tick(verbose=False, sync=True)
    print(f"     B's tick done; store {[(r['next_run_at'], r['fire_claim']) for r in records(jobs)]}", flush=True)


# ----------------------------------------------------------------------------------------------
# Orchestrator side: no baseline imports; one child per case.

def run_child(role, home):
    env = dict(os.environ, HERMES_HOME=str(home), HERMES_RUNTIME_DIR=str(home / "runtime"),
               REPLAY_ROLE=role)
    out = subprocess.run([sys.executable, str(HERE), "--role", role], env=env, text=True,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=600).stdout
    verdicts = []
    for line in out.splitlines():
        if line.startswith("VERDICT "):
            _, name, verdict, rest = line.split(" ", 3)
            verdicts.append((name, verdict, rest))
            print(f"     -> {name}: {verdict.replace('_', ' ')} ({rest})")
        else:
            print(line)
    return verdicts


def main():
    bench = Path(os.environ["HERMES_HOME"])
    print("Case 1, CronOccurrenceOld.cfg: a duplicate record under an external cron provider "
          "(CRON-5)")
    v1 = run_child("twin", bench / "twin")
    print("\nControl, CronOccurrenceOld_TwinTick.cfg (expected to hold): the same twin under one "
          "built-in ticker")
    run_child("control", bench / "control")
    print("\nCase 2, CronOccurrenceOld_Reclaim.cfg then _ReclaimDouble.cfg: two tickers, A's queued "
          "dispatch loses its pending slot (CRON-8)")
    v2 = run_child("ticker-a", bench / "reclaim")
    got = {f"{n} ({r.split(':')[0]})": v for n, v, r in v1 + v2}
    bad = [k for k, v in got.items() if v != "REPRODUCED"]
    if len(got) == 3 and not bad:
        print("REPRODUCED: OneRunPerOccurrence (twin record re-fired by the misfire sweep), "
              "ReclaimedOwnerNeverRuns and OneRunPerOccurrence (pending slot reclaimed from a live "
              "queued dispatch)")
        return 0
    print(f"NOT REPRODUCED: {', '.join(bad) or 'missing verdicts'}")
    return 1


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--role":
        {"twin": role_twin, "control": role_control, "ticker-a": role_ticker_a,
         "ticker-b": role_ticker_b}[sys.argv[2]]()
    else:
        sys.exit(main())
