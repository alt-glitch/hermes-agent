"""Replay the pm_obligation counterexample on the REAL baseline code, one step per TLA+ action.

    V=/home/dev/workspaces/_refs/baseline-home/installs/d556304942465951/environments/7157f3a74a714911bda81c415b8b479c/venv/bin
    BENCH_HOME=/home/dev/workspaces/_refs/tmp/formal/pm_obligation/home-$RANDOM \
      /home/dev/workspaces/_refs/b.sh $V/python /home/dev/workspaces/_refs/wt/formal/formal/pm_obligation/replay_old.py

Trace (RestartObligationOld.cfg, ObligationKept; its first four steps are the
RestartObligationOld_Discharge.cfg trace for DischargeBySuccessor):

  UpdaterRecordsPause -> UpdaterAsksGatewayToDrain -> DrainBudgetRunsOut -> UpdaterIsKilled
  then, to show the loss: GatewayGoesIdleAndExits -> the next launch's recovery finds nothing.

Processes, all real and all started here: G, a bare gateway stand-in (exits 75 once idle after
it accepted the update's pause request, as gateway/restart_when_idle.py request_service_restart
does for a process with no supervisor); the updater, running the real
hermes_cli.update_cmd_posix_pause.arm_pause and hermes_cli.update_cmd_commit.arm_commit_point
(claim_commit_gate_or_refuse -> pause_at_commit_point -> _pause -> record_pause,
mark_stop_requested, _stop_gateways, mark_stop_sent, _ask_to_drain, _leave_running,
resume_paused_set, update_pause_record.sync -> discharge -> _retire; then claim_commit), killed
with SIGKILL where the trace kills it: at the call of arm_commit_obligations, before the host
restart obligation is armed; the next launch, running the real update_pause_record.recover.
A control section runs the same steps with G going idle inside the drain budget.

Patched, all true externals:
  * systemd/launchd discovery (_discover_systemd, _discover_launchd -> none on this host) and the
    process-table scan for `gateway run` command lines (_discover_bare -> G: G is a stand-in whose
    command line is not `hermes gateway run`);
  * the control-socket exchange (gateway.control_socket.pause_gateway_for_update): the request is
    delivered to G as SIGUSR1 and G's ACK is returned in the shape of the real handler
    (gateway/run_bootstrap.py _pause_for_update_handler); the loop-liveness probe answers "alive"
    (busy, not wedged);
  * the clock: the drain budget is 1 s (control: 3 s) instead of minutes;
  * the crash point: arm_commit_obligations reports the state and blocks until the SIGKILL.
Every process gets HERMES_HOME, HERMES_RUNTIME_DIR, HOME, XDG_STATE_HOME and
HERMES_GATEWAY_LOCK_DIR under BENCH_HOME, GIT_OPTIONAL_LOCKS=0 (the pause's read-only git status
of the baseline tree must not refresh its index) and no HERMES_ACTION_ID (CLI update, no
dashboard cancel gate).
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve()
BENCH = Path(os.environ["BENCH_HOME"]).resolve()


def say(*parts):
    print(*parts, flush=True)


# --------------------------------------------------------------------------------------- roles

def role_gateway(home: Path) -> None:
    """G: serves (a turn in flight) until the update's pause request; then exits 75 once idle."""
    gw = home / "gw"
    gw.mkdir(parents=True, exist_ok=True)
    (gw / f"{os.getpid()}.started").write_text(str(time.time()))
    pending = []
    signal.signal(signal.SIGUSR1, lambda *_: pending.append(True))
    while True:
        if pending and (gw / "turn-done").exists():
            (gw / f"{os.getpid()}.exit75").write_text("restart requested, idle: exit 75")
            sys.exit(75)  # GATEWAY_SERVICE_RESTART_EXIT_CODE; no supervisor relaunches a bare gateway
        time.sleep(0.05)


def role_updater(home: Path, gpid: int, budget: float, idle_early: bool) -> None:
    from gateway import control_socket
    from gateway.status import get_process_start_time
    import hermes_cli.gateway as hgw
    from hermes_cli import update_cmd_commit as commit
    from hermes_cli import update_cmd_posix_pause as pp
    from hermes_cli import update_pause_record as pr

    rp = pr.record_path()
    entry = {"pid": gpid, "argv": [sys.executable, str(HERE), "gateway", str(home)], "home": str(home),
             "ct": get_process_start_time(gpid)}
    pp._discover_systemd = lambda: []
    pp._discover_launchd = lambda: []
    pp._discover_bare = lambda service_pids: ([dict(entry)], [])
    pp._drain_budget = lambda: budget
    hgw.probe_gateway_loop_liveness = lambda pid, home=None: "alive"

    real_mark_requested = pr.mark_stop_requested

    def mark_stop_requested(token, pids, markers=None):
        real_mark_requested(token, pids, markers)
        body = json.loads(rp.read_text())
        say(f"STEP 1. UpdaterRecordsPause: record_pause + mark_stop_requested wrote {rp.name}: "
            f"pause_id={body['token']['pause_id'][:8]}, unmapped pids={[u['pid'] for u in body['token']['unmapped']]}, "
            f"stop_requested={body['token']['stop_requested']}")
    pr.mark_stop_requested = mark_stop_requested

    def pause_gateway_for_update(h, **_kw):
        os.kill(gpid, signal.SIGUSR1)  # the request reaches G: request_service_restart (exit 75 once idle)
        if idle_early:
            (Path(h) / "gw" / "turn-done").write_text("1")
        sent = json.loads(rp.read_text())["token"]["stop_sent"]
        say(f"STEP 2. UpdaterAsksGatewayToDrain: mark_stop_sent recorded stop_sent={sent}; G (pid {gpid}) ACKs "
            "pause-for-update: pausing=True (exits 75 at its first idle moment)")
        return {"pausing": True, "already_stopping": False, "adopted_existing": False, "pid": gpid,
                "drain_timeout": 180.0, "force": False, "waiting_on": [{"kind": "turn"}]}
    control_socket.pause_gateway_for_update = pause_gateway_for_update

    real_leave = pp._leave_running

    def leave_running(token, entries):
        real_leave(token, entries)
        say(f"STEP 3. DrainBudgetRunsOut: _leave_running dropped G from the token "
            f"(unmapped={token.get('unmapped')}, left_pending={token.get('left_pending')}, in memory only)")
    pp._leave_running = leave_running

    def crash_point(root, expected_sha):
        token = pp._RUN or {}
        retired = rp.with_suffix(".retired")
        state = {
            "record_exists": rp.exists(),
            "claims": [p.name for p in pr._claims(rp)],
            "retired_ids": json.loads(retired.read_text())["ids"] if retired.exists() else [],
            "pause_id": token.get("pause_id"),
            "g_same_incarnation_alive": pp._alive(gpid, entry["ct"]),
            "posix_pause_verdict": token.get("posix_pause_verdict"),
            "left_pending": token.get("left_pending"),
            "unmapped": [u.get("pid") for u in token.get("unmapped") or []],
        }
        (home / "crash-point.json").write_text(json.dumps(state))
        say("CRASH_POINT", json.dumps(state))
        time.sleep(600)
    commit.arm_commit_obligations = crash_point

    pp.arm_pause(no_gateway_restart=False)
    refused = commit.arm_commit_point(["git"], pr.install_root(), "0" * 40, pre="0" * 40, target="0" * 40,
                                      stash=None)
    say(f"arm_commit_point returned without reaching the crash point: {refused!r}")


def role_launch(home: Path) -> None:
    from hermes_cli import update_pause_record as pr
    from hermes_cli.update_host_obligation import host_obligation_path, host_obligation_present
    rp = pr.record_path()
    retired = rp.with_suffix(".retired")
    orphans = pr.orphans()
    seen = {
        "record_exists": rp.exists(),
        "claims": [p.name for p in pr._claims(rp)],
        "retired_ids": json.loads(retired.read_text())["ids"] if retired.exists() else [],
        "orphans": [{"file": src.name, "unmapped": [u.get("pid") for u in body["token"].get("unmapped") or []],
                     "argv_known": all(u.get("argv") for u in body["token"].get("unmapped") or [])}
                    for src, body in orphans],
        "host_obligation": host_obligation_present(),
        "host_obligation_path_under_bench": str(host_obligation_path()).startswith(str(BENCH)),
    }
    say("LAUNCH_SEES", json.dumps(seen))
    if os.environ.get("REPLAY_RUN_RECOVER") == "1":
        pr.recover(argv=["chat"])  # the start-of-run recovery every `hermes` command runs first
        say("LAUNCH_RECOVER_DONE")


# ---------------------------------------------------------------------------------------- driver

def section_env(name: str) -> tuple[dict, Path]:
    root = BENCH / name
    home = root / "hermes-home"
    for d in (home, root / "runtime", root / "userhome", root / "xdg-state", root / "gateway-locks"):
        d.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env.pop("HERMES_ACTION_ID", None)
    env.update(HERMES_HOME=str(home), HERMES_RUNTIME_DIR=str(root / "runtime"), HOME=str(root / "userhome"),
               XDG_STATE_HOME=str(root / "xdg-state"), HERMES_GATEWAY_LOCK_DIR=str(root / "gateway-locks"),
               GIT_OPTIONAL_LOCKS="0", PYTHONUNBUFFERED="1")
    return env, home


def wait_for(pred, timeout: float) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.05)
    return False


def run_updater(env: dict, home: Path, gpid: int, budget: float, idle_early: bool):
    """Start the updater; relay its lines until it reports the crash point; return (proc, state)."""
    upd = subprocess.Popen([sys.executable, str(HERE), "updater", str(home), str(gpid), str(budget),
                            "1" if idle_early else "0"],
                           env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    state = None
    deadline = time.monotonic() + 60
    for line in upd.stdout:
        line = line.rstrip("\n")
        if line.startswith("CRASH_POINT "):
            state = json.loads(line.split(" ", 1)[1])
            break
        if line.startswith("STEP "):
            say(line[5:])
        elif line.strip():
            say(f"     | {line.strip()}")
        if time.monotonic() > deadline:
            break
    return upd, state


def launch(env: dict, home: Path, run_recover: bool) -> dict:
    env = {**env, "REPLAY_RUN_RECOVER": "1" if run_recover else "0"}
    out = subprocess.run([sys.executable, str(HERE), "launch", str(home)], env=env, capture_output=True,
                         text=True, timeout=120)
    seen = None
    for line in out.stdout.splitlines():
        if line.startswith("LAUNCH_SEES "):
            seen = json.loads(line.split(" ", 1)[1])
    if seen is None:
        say(f"     launch output: {out.stdout[-800:]} {out.stderr[-800:]}")
    return seen or {}


def started(home: Path) -> list[str]:
    return sorted(p.name for p in (home / "gw").glob("*.started"))


def main_section() -> tuple[bool, bool]:
    say("=== RestartObligationOld.cfg -> ObligationKept (and RestartObligationOld_Discharge.cfg -> DischargeBySuccessor)")
    env, home = section_env("main")
    g = subprocess.Popen([sys.executable, str(HERE), "gateway", str(home)], env=env)
    wait_for(lambda: (home / "gw" / f"{g.pid}.started").exists(), 20)
    say(f"0. Init: bare gateway G (pid {g.pid}) serves {home.name} with a turn in flight; no record, no host obligation")
    upd, state = run_updater(env, home, g.pid, 1.0, idle_early=False)
    if state is None:
        say("   the updater never reached the crash point")
        upd.kill()
        g.kill()
        return False, False
    say(f"   at arm_commit_obligations (host obligation not yet armed): record exists={state['record_exists']}, "
        f"claims={state['claims']}, retired ids={[i[:8] for i in state['retired_ids']]} "
        f"(pause_id {str(state['pause_id'])[:8]}), G same incarnation alive={state['g_same_incarnation_alive']}, "
        f"left_pending={state['left_pending']} (memory only)")
    discharge = (not state["record_exists"] and not state["claims"] and state["pause_id"] in state["retired_ids"]
                 and state["g_same_incarnation_alive"] and started(home) == [f"{g.pid}.started"])
    os.kill(upd.pid, signal.SIGKILL)
    upd.wait()
    say(f"4. UpdaterIsKilled: SIGKILL of the updater (pid {upd.pid}) at arm_commit_obligations; exit {upd.returncode}")
    (home / "gw" / "turn-done").write_text("1")
    g.wait(timeout=20)
    say(f"5. (past the trace) GatewayGoesIdleAndExits: G's turn finishes; it exits {g.returncode} (restart requested, no supervisor)")
    seen = launch(env, home, run_recover=True)
    time.sleep(2.0)  # a relaunch would have written its .started file by now
    say(f"6. (past the trace) the next launch runs update_pause_record.recover; LaunchResumesPausedGateway has nothing to resume: record exists={seen.get('record_exists')}, "
        f"claims={seen.get('claims')}, orphans()={seen.get('orphans')}, host obligation armed={seen.get('host_obligation')} "
        f"(its path under BENCH_HOME: {seen.get('host_obligation_path_under_bench')}); gateways ever started: {started(home)}")
    kept_broken = (g.returncode == 75 and seen.get("record_exists") is False and seen.get("claims") == []
                   and seen.get("orphans") == [] and seen.get("host_obligation") is False
                   and seen.get("host_obligation_path_under_bench") is True and started(home) == [f"{g.pid}.started"])
    return discharge, kept_broken


def control_section() -> bool:
    say("=== control: same steps, G goes idle inside the drain budget")
    env, home = section_env("control")
    g = subprocess.Popen([sys.executable, str(HERE), "gateway", str(home)], env=env)
    wait_for(lambda: (home / "gw" / f"{g.pid}.started").exists(), 20)
    upd, state = run_updater(env, home, g.pid, 3.0, idle_early=True)
    if state is None:
        upd.kill()
        g.kill()
        return False
    os.kill(upd.pid, signal.SIGKILL)
    upd.wait()
    g.wait(timeout=20)
    seen = launch(env, home, run_recover=False)
    say(f"   G exited {g.returncode} inside the budget; at the same crash point the record exists="
        f"{state['record_exists']}; after the SIGKILL the next launch's orphans()={seen.get('orphans')}: "
        "recover() would claim it and replay G's argv (not run here: _resume_claimed takes the checkout "
        "lock in the baseline tree's .git)")
    orphans = seen.get("orphans") or []
    return (state["record_exists"] and len(orphans) == 1 and orphans[0]["unmapped"] == [g.pid]
            and orphans[0]["argv_known"])


def main() -> int:
    discharge, kept_broken = main_section()
    control = control_section()
    found = []
    if discharge:
        found.append("DischargeBySuccessor (RestartObligationOld_Discharge.cfg: the record's entry for G was "
                     "retired while G's asked incarnation still ran, no successor)")
    if kept_broken:
        found.append("ObligationKept (RestartObligationOld.cfg: SIGKILL before the host obligation; G exited 75 "
                     "and nothing durable owes it)")
    say(f"   control (G idle inside the budget keeps its record, the next launch would resume it): {control}")
    if discharge and kept_broken and control:
        say("REPRODUCED: " + "; ".join(found) + " on the real baseline code")
        return 0
    say(f"NOT REPRODUCED: discharge={discharge} obligation_kept_broken={kept_broken} control={control}")
    return 1


if __name__ == "__main__":
    role = sys.argv[1] if len(sys.argv) > 1 else "main"
    if role == "gateway":
        role_gateway(Path(sys.argv[2]))
    elif role == "updater":
        role_updater(Path(sys.argv[2]), int(sys.argv[3]), float(sys.argv[4]), sys.argv[5] == "1")
    elif role == "launch":
        role_launch(Path(sys.argv[2]))
    else:
        sys.exit(main())
