"""Replay the pm_generation counterexamples on the REAL baseline code, one step per TLA+ action.

    V=/home/dev/workspaces/_refs/baseline-home/installs/d556304942465951/environments/7157f3a74a714911bda81c415b8b479c/venv/bin
    BENCH_HOME=/home/dev/workspaces/_refs/tmp/formal/pm_generation/home-$RANDOM \
      /home/dev/workspaces/_refs/b.sh $V/python formal/pm_generation/replay_old.py

Five sections, each in its own subprocess with its own HERMES_HOME, HERMES_RUNTIME_DIR and HOME
under BENCH_HOME (b.sh points HERMES_RUNTIME_DIR at the shared baseline store; every section
overrides it, and E refuses to run gc unless every root it sweeps is under BENCH_HOME):

  A  UpdateLockOld.cfg          NoWedge     (PM-01 a: v2 marker, reused pid, unreadable ct, clock ahead)
  B  UpdateLockOld_Legacy.cfg   NoWedge     (PM-01 b: legacy .update-incomplete "pid=N", reused pid)
  C  TreeSwitchOld.cfg          NeverMixed  (PM-02 a: a launch during a live tree move)
  D  TreeSwitchOld_Reused.cfg   NeverMixed  (PM-02 b: the killed updater's pid number is reused)
  E  GenerationGcOld.cfg        GcReclaimsUnused (PM-03: side environment generations never collected)

Real code: hermes_cli.update_lock.UpdateLock (acquire, the marker judge), the kernel checkout
lock, hermes_cli._early_recovery (recover_if_needed, restore_interrupted_pull),
hermes_cli.venv_sync._finish_source_update, hermes_cli.update_cmd_commit.arm_tree_move, git,
pm.operations.ensure_environment / _ensure_generation, pm.cli.cmd_gc. Updaters are real
subprocesses killed with SIGKILL at the trace's step.

Patched, and why (all true externals):
  * the process table, for "the dead updater's pid number now belongs to another process": a
    pid cannot be handed out on demand without root, so update_lock._pid_alive /
    process_create_time (A) and os.kill(pid, 0) (B, D) answer for that one number as the kernel
    would after the reuse; the judges that read them are the real ones;
  * the clock: the updater's wall clock a day ahead (A: VM RTC ahead, later corrected), 25 min
    passing (A), the legacy marker's mtime 343 days back (B), a generation's age (E);
  * E: the PM toolchain lookup (pm._uv._toolchain, a download) and the uv build
    (pm.operations.build_environment) become a stdlib venv.create into the same path;
  * C, D: "git writes one file" is the target blob written in place by the replay (git's own
    write, file by file, is what the model's GitWritesFile step stands for).
"""
from __future__ import annotations

import importlib.util
import io
import os
import signal
import subprocess
import sys
import time
from contextlib import redirect_stderr
from pathlib import Path

SECTIONS = [
    ("A", "NoWedge", "UpdateLockOld.cfg"),
    ("B", "NoWedge", "UpdateLockOld_Legacy.cfg"),
    ("C", "NeverMixed", "TreeSwitchOld.cfg"),
    ("D", "NeverMixed", "TreeSwitchOld_Reused.cfg"),
    ("E", "GcReclaimsUnused", "GenerationGcOld.cfg"),
]
HERE = Path(__file__).resolve()


def say(*parts):
    print(*parts, flush=True)


def verdict(invariant, ok, why):
    say(f"VERDICT {invariant} {'REPRODUCED' if ok else 'NOT'} {why}")


def home() -> Path:
    return Path(os.environ["HERMES_HOME"])


def wait_file(path: Path, timeout=20.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if path.exists():
            return True
        time.sleep(0.02)
    say(f"   (timed out waiting for {path.name})")
    return False


def spawn(role: str) -> subprocess.Popen:
    """A real second process (an updater) running this file in `role`, same HERMES_HOME."""
    return subprocess.Popen([sys.executable, str(HERE), role], env=dict(os.environ))


def kill9(proc: subprocess.Popen) -> None:
    os.kill(proc.pid, signal.SIGKILL)
    proc.wait()


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


def make_repo(repo: Path) -> tuple[str, str]:
    """A checkout at `pre` (a.py, b.py say "pre"); commit `post` (both say "post") is fetched."""
    repo.mkdir(parents=True)
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.email", "r@example.invalid")
    git(repo, "config", "user.name", "replay")
    for version in ("pre", "post"):
        for name in ("a", "b"):
            (repo / f"{name}.py").write_text(f'VERSION = "{version}"\n')
        git(repo, "add", "a.py", "b.py")
        git(repo, "commit", "-q", "-m", version)
        if version == "pre":
            pre = git(repo, "rev-parse", "HEAD")
    post = git(repo, "rev-parse", "HEAD")
    git(repo, "branch", "-q", "upstream", post)
    git(repo, "reset", "-q", "--hard", pre)
    return pre, post


def import_tree(repo: Path) -> dict[str, str]:
    """What a launch imports: each module of the checkout, from disk, as Python loads it."""
    got = {}
    for name in ("a", "b"):
        spec = importlib.util.spec_from_file_location(f"tree_{name}_{time.monotonic_ns()}", repo / f"{name}.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        got[name] = mod.VERSION
    return got


def reuse_pid_os_kill(pid: int):
    """After the reuse, signal 0 to `pid` succeeds: the number names a live process again."""
    real = os.kill

    def kill(p, sig):
        if p == pid and sig == 0:
            return None
        return real(p, sig)
    os.kill = kill
    return lambda: setattr(os, "kill", real)


# ---------------------------------------------------------------------------------------------
# A: PM-01 (a) the v2 marker judge
# ---------------------------------------------------------------------------------------------

def role_a_updater():
    real = time.time
    time.time = lambda: real() + 86400  # this machine's wall clock is a day ahead
    from hermes_cli.update_lock import UpdateLock
    lock = UpdateLock(install_root=home() / "repo")
    ok = lock.acquire()
    (home() / "a.ready").write_text(str(ok))
    time.sleep(600)


def section_a():
    from hermes_cli import update_lock as ul
    repo = home() / "repo"
    make_repo(repo)
    p1 = spawn("A-updater")
    wait_file(home() / "a.ready")
    marker = ul.update_marker_path()
    raw = marker.read_bytes()
    say(f"1. P1Acquires: `hermes update` (pid {p1.pid}, clock a day ahead) UpdateLock.acquire() -> "
        f"{(home() / 'a.ready').read_text()}; marker {raw!r}")
    kill9(p1)
    say(f"2. P1IsKilled: SIGKILL; checkout lock held now: {ul.checkout_lock_held(repo)}; marker still there: {marker.exists()}")
    real_alive, real_ct = ul._pid_alive, ul.process_create_time
    ul._pid_alive = lambda pid: True if pid == p1.pid else real_alive(pid)
    ul.process_create_time = lambda pid=None: None if pid == p1.pid else real_ct(pid)
    say(f"3. PidReused: pid {p1.pid} now names an unrelated live process whose creation time cannot be read")
    real_time = time.time
    time.time = lambda: real_time() + 25 * 60
    say("4. CeilingPasses: 25 minutes later (the 20-minute UPDATE_MARKER_MAX_AGE_SECONDS ceiling has passed)")
    p2 = ul.UpdateLock(install_root=repo)
    ok = p2.acquire()
    say(f"5. P2TriesToAcquire: UpdateLock.acquire() -> {ok}; holder pid {p2.holder.pid if p2.holder else None}; "
        f"judge_marker -> {ul.judge_marker(raw)}; marker age seen {ul._parse_marker(raw).age():.0f} s")
    say(f"   {ul.describe_holder(p2.holder)}")
    # Controls on the same bytes: the verdict is the clock and the unreadable creation time.
    started = ul._parse_marker(raw).started_at
    time.time = lambda: started + 25 * 60
    in_step = ul.judge_marker(raw)
    time.time = lambda: real_time() + 25 * 60
    ul.process_create_time = lambda pid=None: 1.0 if pid == p1.pid else real_ct(pid)
    readable = ul.judge_marker(raw)
    say(f"   controls: clocks in step -> {in_step}; reused pid's creation time readable -> {readable}")
    verdict("NoWedge", ok is False and p2.holder is not None and p2.holder.pid == p1.pid
            and in_step[0] == "dead" and readable[0] == "dead",
            f"a dead updater's marker refuses `hermes update` 25 min later, and keeps refusing until the "
            f"reader's clock passes started_at + 20 min ({(started - real_time()) / 3600:.1f} h from now) "
            "or the unrelated pid exits")


# ---------------------------------------------------------------------------------------------
# B: PM-01 (b) the legacy breadcrumb judge
# ---------------------------------------------------------------------------------------------

def role_b_updater():
    root = home() / "checkout"
    (root / ".update-incomplete").write_text(f"pid={os.getpid()}\n")  # an older `hermes update`
    (home() / "b.ready").write_text("1")
    time.sleep(600)


def section_b():
    root = home() / "checkout"
    root.mkdir()
    (root / "pyproject.toml").write_text('[project]\nname = "hermes-agent"\nversion = "0"\n')
    p1 = spawn("B-updater")
    wait_file(home() / "b.ready")
    marker = root / ".update-incomplete"
    say(f"1. P1Acquires: an older `hermes update` (pid {p1.pid}) wrote {marker.name}: {marker.read_text()!r} (no lock)")
    kill9(p1)
    say("2. P1IsKilled: SIGKILL; the breadcrumb stays")
    restore_kill = reuse_pid_os_kill(p1.pid)
    say(f"3. PidReused: after a reboot pid {p1.pid} names an unrelated live process")
    old = time.time() - 343 * 86400
    os.utime(marker, (old, old))
    say("4. CeilingPasses: the breadcrumb is 343 days old")
    import pm.recovery
    from hermes_cli import _early_recovery as er
    from hermes_cli import venv_sync
    calls = []
    pm.recovery.repair_dependencies = lambda r: calls.append(str(r))
    err = io.StringIO()
    with redirect_stderr(err):
        repaired = er.recover_if_needed(project_root=root, argv=["chat"])
    try:
        venv_sync._finish_source_update(root, current=False, pending=root / ".pending")
        finish = "returned"
    except RuntimeError as exc:
        finish = f"RuntimeError: {exc}"
    blocked_calls = len(calls)
    say(f"5. P2TriesToAcquire: _marker_owner_is_live -> {er._marker_owner_is_live(marker)}; "
        f"recover_if_needed -> {repaired}, repair_dependencies called {len(calls)} times; "
        f"_finish_source_update -> {finish}")
    restore_kill()
    with redirect_stderr(err):
        control = er.recover_if_needed(project_root=root, argv=["chat"])
    say(f"   control, same breadcrumb with pid {p1.pid} not reused: recover_if_needed -> {control}, "
        f"repair_dependencies called {len(calls)} times, breadcrumb left: {marker.exists()}")
    verdict("NoWedge", repaired is False and blocked_calls == 0 and finish.startswith("RuntimeError")
            and control is True and len(calls) == 1,
            "a 343-day-old breadcrumb naming a reused pid stops dependency repair and fails every source "
            "update completion for as long as that unrelated process lives")


# ---------------------------------------------------------------------------------------------
# C, D: PM-02 the in-place tree move and the launch-time restore
# ---------------------------------------------------------------------------------------------

def role_tree_updater(written: str):
    from hermes_cli.update_cmd_commit import arm_tree_move
    from hermes_cli.update_lock import UpdateLock
    repo = home() / "repo"
    pre, post = (home() / "shas").read_text().split()
    lock = UpdateLock(install_root=repo)
    ok = lock.acquire()
    marker = arm_tree_move(["git"], repo, pre=pre, target=post, stash=None)
    blob = git(repo, "show", f"{post}:{written}.py")
    (repo / f"{written}.py").write_text(blob + "\n")  # git writes this file of the target, in place
    (home() / "tree.ready").write_text(f"{ok} {marker}")
    time.sleep(600)


def tree_setup(written: str):
    repo = home() / "repo"
    pre, post = make_repo(repo)
    (home() / "shas").write_text(f"{pre} {post}")
    updater = spawn(f"tree-updater-{written}")
    wait_file(home() / "tree.ready")
    ok, marker = (home() / "tree.ready").read_text().split(" ", 1)
    say(f"1. UpdaterArmsMove: `hermes update` (pid {updater.pid}) UpdateLock.acquire() -> {ok}; "
        f"arm_tree_move wrote {Path(marker).name}: {Path(marker).read_text().splitlines()[:3]}")
    say(f"2. GitWritesFile({written}): {written}.py now holds the target; on disk {import_tree(repo)}; "
        f"HEAD still {git(repo, 'rev-parse', 'HEAD')[:8]} (pre)")
    return repo, updater, Path(marker)


def launch(repo: Path):
    from hermes_cli import _early_recovery as er
    err = io.StringIO()
    with redirect_stderr(err):
        restored = er.restore_interrupted_pull(repo)
    note = " ".join(err.getvalue().split())[:110]
    return restored, note, import_tree(repo)


def section_c():
    repo, updater, marker = tree_setup("b")
    restored, note, got = launch(repo)
    say(f"3. LaunchRuns: restore_interrupted_pull -> {restored} ({note!r}); the launch imports {got}")
    mixed = len(set(got.values())) > 1
    kill9(updater)
    restored2, _, got2 = launch(repo)
    say(f"   control, after the updater is killed (no pid reuse): restore_interrupted_pull -> {restored2}; "
        f"imports {got2}; marker left: {marker.exists()}")
    verdict("NeverMixed", restored is False and mixed and restored2 is True and set(got2.values()) == {"pre"},
            f"a launch during the live move printed a warning and then imported {got}")


def section_d():
    repo, updater, marker = tree_setup("a")
    kill9(updater)
    from hermes_cli import update_lock as ul
    say(f"3. UpdaterIsKilled: SIGKILL; checkout lock held: {ul.checkout_lock_held(repo)}; marker left: {marker.exists()}")
    restore_kill = reuse_pid_os_kill(updater.pid)
    say(f"4. PidReused: pid {updater.pid} names another live process (marker {time.time() - marker.stat().st_mtime:.0f} s old, "
        "younger than _INTERRUPTED_PULL_MAX_AGE_SECONDS = 600)")
    restored, note, got = launch(repo)
    say(f"5. LaunchRuns: restore_interrupted_pull -> {restored} (_claim_owner_alive: the marker's pid answers "
        f"os.kill(pid, 0)); the launch imports {got}")
    mixed = len(set(got.values())) > 1
    restore_kill()
    restored2, _, got2 = launch(repo)
    say(f"   control, same state without the reuse: restore_interrupted_pull -> {restored2}; imports {got2}")
    verdict("NeverMixed", restored is False and mixed and restored2 is True and set(got2.values()) == {"pre"},
            f"after the killed updater's pid was reused the launch skipped the restore and imported {got}")


# ---------------------------------------------------------------------------------------------
# E: PM-03 side environment generations
# ---------------------------------------------------------------------------------------------

def section_e():
    import argparse
    import venv

    import pm._uv
    import pm.operations as ops
    from pm import paths
    from pm.environments import installs_root

    bench = home().resolve()
    roots = {"store_root": paths.store_root(), "writable_store_root": paths.writable_store_root(),
             "installs_root": installs_root()}
    outside = {k: str(v) for k, v in roots.items() if not Path(v).resolve().is_relative_to(bench)}
    if outside:
        say(f"   refusing to run gc: roots outside BENCH_HOME {outside}")
        verdict("GcReclaimsUnused", False, "unsafe environment")
        return
    pm._uv._toolchain = lambda **kw: (Path("/usr/bin/true"), Path(sys.executable))

    def build_environment(*, source, out, python, frozen, explicit, timeout):
        venv.create(out, symlinks=True, with_pip=False)
        return out / "bin" / "python"
    ops.build_environment = build_environment

    name = "replay-side"
    root = ops._environment_root(name, None)
    ops.ensure_environment(name, ["six==1.16.0"], explicit=True)
    g1 = ops._selection(root)["generation"]
    say(f"0. Init: `hermes pm environment {name}` built and selected {g1[:12]}")
    ops.ensure_environment(name, ["six==1.17.0"], explicit=True)
    sel = ops._selection(root)["generation"]
    say(f"1-2. InstallerStartsBuild, InstallerSelects: a changed requirement built and selected {sel[:12]}; "
        f"active.json names {sel[:12]}")
    old = time.time() - 2 * 86400
    for path in [root / g1, *(root / g1).rglob("*")]:
        os.utime(path, (old, old), follow_symlinks=False)
    say(f"3. GraceElapses({g1[:12]}): two days old, nothing runs from it")
    out = io.StringIO()
    from contextlib import redirect_stdout
    with redirect_stdout(out):
        import pm.cli
        pm.cli.cmd_gc(argparse.Namespace())
    gens = sorted(p.name[:12] for p in root.glob("gen-*"))
    say(f"4. GcRuns: `hermes pm gc` -> {out.getvalue().strip()!r}")
    say(f"   {root.relative_to(bench)} still holds {gens}; selected {sel[:12]}")
    verdict("GcReclaimsUnused", (root / g1).is_dir() and g1 != sel,
            f"the superseded generation {g1[:12]} survives `hermes pm gc`: no collector visits side environment roots")


RUNNERS = {"A": section_a, "B": section_b, "C": section_c, "D": section_d, "E": section_e,
           "A-updater": role_a_updater, "B-updater": role_b_updater,
           "tree-updater-a": lambda: role_tree_updater("a"), "tree-updater-b": lambda: role_tree_updater("b")}


def isolate(base: Path, section: str) -> dict:
    h = base / section
    (h / "_userhome").mkdir(parents=True, exist_ok=True)
    return dict(os.environ, HERMES_HOME=str(h), HERMES_RUNTIME_DIR=str(h / "_runtime"),
                HOME=str(h / "_userhome"), GIT_CONFIG_NOSYSTEM="1")


def main():
    if len(sys.argv) == 2:
        RUNNERS[sys.argv[1]]()
        return 0
    base = Path(os.environ["HERMES_HOME"])
    got, missed = [], []
    for section, invariant, cfg in SECTIONS:
        say(f"\n=== {section}: {cfg} -> {invariant}")
        proc = subprocess.run([sys.executable, __file__, section], env=isolate(base, section),
                              capture_output=True, text=True, timeout=300)
        lines = proc.stdout.splitlines()
        for line in lines:
            if not line.startswith("VERDICT "):
                say(line)
        mark = next((ln for ln in lines if ln.startswith("VERDICT ")), None)
        if mark and mark.split()[2] == "REPRODUCED":
            say(f"   -> {invariant} reproduced: {mark.split(' ', 3)[3]}")
            got.append(f"{invariant} ({cfg})")
        else:
            say(f"   -> {invariant} NOT reproduced (exit {proc.returncode})\n{proc.stderr[-3000:]}")
            missed.append(f"{invariant} ({cfg})")
    say("")
    if missed:
        say(f"NOT REPRODUCED: {', '.join(missed)}" + (f"; reproduced: {', '.join(got)}" if got else ""))
        return 1
    say(f"REPRODUCED: {', '.join(got)} on the real baseline code")
    return 0


if __name__ == "__main__":
    sys.exit(main())
