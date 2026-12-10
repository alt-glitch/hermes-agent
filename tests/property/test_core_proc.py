"""Process identity and leases (PID-1, PM-01, GD-13, CRON-8, KB-4): one comparator says SAME only
for the same incarnation, a pid-stamped marker is live only while proven or young, and a
kernel-held lease is never held twice, frees the moment its holder dies, and fences off a
superseded holder's writes."""

from __future__ import annotations

import itertools
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import textwrap
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import pytest
from hypothesis import HealthCheck, assume, example, given, settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, precondition, rule

import process_identity
from hermes_core import proc
from hermes_core.proc import LeaseRecord, ProcessId, Verdict

ROOT = Path(__file__).resolve().parents[2]
# The host facts the model assumes, independent of the implementation's tolerance: one reading of
# a start time is off by at most 1 s (macOS kern.boottime moves, whole-second writers), and a pid
# is handed to a new process at least 5 s after its previous holder started.
DRIFT = 100
GAP = 500
INIT_NS = "4026531836"  # the initial PID namespace has this inode on every boot
READER = 999
CEILING = 20 * 60
ALL_KNOWN = frozenset({"rec_start", "rec_boot", "rec_ns", "live_start", "here_boot", "here_ns"})


# --- a modeled process table (PID-1, PM-01) ----------------------------------------------------

@dataclass(frozen=True)
class Proc:
    pid: int
    start: int  # true start: ticks since its boot (Linux) or since the epoch
    boot: int
    ns: str | None
    state: str  # running | zombie | reaped


@dataclass(frozen=True)
class World:
    """A host's process history, one reader in it, and the stamp of one incarnation to judge."""

    linux: bool  # boot-relative ticks, boot ids, namespaces; else epoch ticks and none of those
    procs: tuple[Proc, ...]
    boot: int  # the running boot
    recorded: int  # index of the incarnation the stamp names
    reader_ns: str | None  # the namespace the reader really runs in
    known: frozenset[str]  # which readings succeeded (ALL_KNOWN names them)
    rec_drift: int
    live_drift: int

    def judge(self) -> tuple[ProcessId, ProcessId | None, ProcessId, bool, bool]:
        """(stamp, what ProcessId.read finds under its pid, the reader, whether the stamped process
        is what the reader finds, whether it runs at all)."""
        target, known = self.procs[self.recorded], self.known

        def boot(n: int) -> str | None:
            return f"boot-{n}" if self.linux else None

        recorded = ProcessId(target.pid, target.start + self.rec_drift if "rec_start" in known else None,
                             boot(target.boot) if "rec_boot" in known else None,
                             target.ns if "rec_ns" in known else None)
        here_boot = boot(self.boot) if "here_boot" in known else None
        here_ns = self.reader_ns if "here_ns" in known else None
        occupant = next((p for p in self.procs if p.state == "running" and p.boot == self.boot
                         and p.ns == self.reader_ns and p.pid == target.pid), None)
        # ProcessId.read's contract: ticks only with their boot; absence only in a named namespace.
        if self.linux and here_ns is None:
            live: ProcessId | None = ProcessId(target.pid, None, here_boot, None)
        elif occupant is None:
            live = None
        else:
            readable = "live_start" in known and (here_boot is not None or not self.linux)
            live = ProcessId(target.pid, occupant.start + self.live_drift if readable else None, here_boot, here_ns)
        alive = target.state == "running" and target.boot == self.boot
        return recorded, live, ProcessId(READER, None, here_boot, here_ns), occupant is target, alive


@st.composite
def worlds(draw: st.DrawFn) -> World:
    linux = draw(st.booleans())
    namespaces = [INIT_NS, "4026532221"] if linux else [None]
    procs: list[Proc] = []
    boot = now = 0
    for action in draw(st.lists(st.sampled_from(["spawn", "spawn", "exit", "reap", "reboot"]), min_size=1, max_size=20)):
        if action == "spawn":
            ns = draw(st.sampled_from(namespaces))
            taken = {p.pid for p in procs if p.boot == boot and p.ns == ns and p.state != "reaped"}
            free = [pid for pid in (1, 2, 3) if pid not in taken]
            if free:  # a small pid space, so pids are reused
                now += draw(st.sampled_from([GAP, GAP + 1, 5 * GAP]))
                procs.append(Proc(draw(st.sampled_from(free)), now, boot, ns, "running"))
        elif action in ("exit", "reap"):
            before, after = ("running", "zombie") if action == "exit" else ("zombie", "reaped")
            candidates = [i for i, p in enumerate(procs) if p.state == before]
            if candidates:
                i = draw(st.sampled_from(candidates))
                procs[i] = replace(procs[i], state=after)
        else:  # every process dies; boot ticks restart (early services reuse pid and tick), epoch runs on
            procs = [replace(p, state="reaped") for p in procs]
            boot += 1
            now = 0 if linux else now
    if not procs:
        procs.append(Proc(1, GAP, boot, namespaces[0], "running"))
    one_missing = st.sampled_from(sorted(ALL_KNOWN)).map(lambda flag: ALL_KNOWN - {flag})
    known = draw(st.one_of(st.just(ALL_KNOWN), one_missing, st.frozensets(st.sampled_from(sorted(ALL_KNOWN)))))
    return World(linux, tuple(procs), boot, draw(st.integers(0, len(procs) - 1)), draw(st.sampled_from(namespaces)),
                 known, draw(st.integers(-DRIFT, DRIFT)), draw(st.integers(-DRIFT, DRIFT)))


# gateway/status.py:862 `_start_times_conflict(100, 101)` is True: a live macOS owner read 1 tick off.
DRIFTED = World(False, (Proc(1, GAP, 0, None, "running"),), 0, 0, None, ALL_KNOWN, 0, 1)
# `_start_times_conflict(None, 5)` is False: a stamp without a start accepted the pid's next process.
RECYCLED = World(True, (Proc(2, GAP, 0, INIT_NS, "reaped"), Proc(2, 5 * GAP, 0, INIT_NS, "running")),
                 0, 0, INIT_NS, ALL_KNOWN - {"rec_start"}, 0, 0)
# A pid handed on 5 s after its last holder started: no tolerance may stretch that far.
REUSED_SOON = replace(RECYCLED, procs=(Proc(2, GAP, 0, INIT_NS, "reaped"), Proc(2, 2 * GAP, 0, INIT_NS, "running")),
                      known=ALL_KNOWN)
# 7af94f3fda / 342d2718f9: a live holder in a sibling container's namespace is invisible here, not dead.
SIBLING = World(True, (Proc(1, GAP, 0, "4026532221", "running"),), 0, 0, INIT_NS, ALL_KNOWN, 0, 0)
# hermes_cli/process_identity.py `_entry_boot`: early services get the same pid at the same tick on
# every boot, so boot ticks recorded without their boot id prove nothing after a reboot.
EARLY_BOOT = World(True, (Proc(1, GAP, 0, INIT_NS, "reaped"), Proc(1, GAP, 1, INIT_NS, "running")),
                   1, 0, INIT_NS, ALL_KNOWN - {"rec_boot"}, 0, 0)
# hermes_cli/process_identity.py `_EARLIER_BOOT`: a stamp from an earlier boot matches nothing alive.
REBOOTED = replace(EARLY_BOOT, known=ALL_KNOWN)
# probes/marker_future.py: started_at in the future, its pid now an unrelated live process (v1: no
# creation time recorded; v2: the live one unreadable).
FUTURE_V1 = replace(RECYCLED, procs=(Proc(3, GAP, 0, INIT_NS, "reaped"), Proc(3, 5 * GAP, 0, INIT_NS, "running")))
FUTURE_V2 = replace(FUTURE_V1, known=ALL_KNOWN - {"live_start"})
# A legacy `.update-incomplete` holding only `pid=1`, written before a reboot, 343 days old.
LEGACY_PID1 = World(True, (Proc(1, GAP, 0, INIT_NS, "reaped"), Proc(1, GAP, 1, INIT_NS, "running")),
                    1, 0, INIT_NS, frozenset({"live_start", "here_boot", "here_ns"}), 0, 0)


@settings(max_examples=500, deadline=None)
@given(worlds())
@example(DRIFTED)
@example(RECYCLED)
@example(EARLY_BOOT)
@example(REBOOTED)
@example(REUSED_SOON)
@example(SIBLING)
def test_one_comparator_proves_same_only_for_the_same_incarnation(world: World) -> None:
    recorded, live, here, visible, alive = world.judge()
    got = proc.same(recorded, live, here)
    if got is Verdict.SAME:
        assert visible, "judged live, but another incarnation (or nothing) runs under that pid"
    if got is Verdict.OTHER:
        assert not alive, "judged gone while the recorded process runs"
    if recorded.start_ticks is None:
        assert got is not Verdict.SAME, "a stamp without a start time proved an incarnation"
    if world.known == ALL_KNOWN and recorded.pidns == here.pidns:
        assert got is (Verdict.SAME if visible else Verdict.OTHER), "complete readings left it undecided"


@settings(max_examples=400, deadline=None)
@given(world=worlds(), age=st.one_of(st.floats(-3 * CEILING, 3 * CEILING), st.sampled_from([0.0, float(CEILING)])))
@example(world=FUTURE_V1, age=-60.0)
@example(world=FUTURE_V2, age=-60.0)
@example(world=LEGACY_PID1, age=343 * 86400.0)
def test_a_marker_is_live_only_while_proven_or_young(world: World, age: float) -> None:
    recorded, live, here, visible, _ = world.judge()
    is_live = proc.record_live(proc.same(recorded, live, here), age, CEILING)
    if is_live and not visible:
        assert 0 <= age <= CEILING, "an unproven marker dated in the future or past its ceiling stayed live"
    if world.known == ALL_KNOWN and recorded.pidns == here.pidns:
        assert is_live == visible, "a provable writer was judged by the marker's clock"


# --- real processes: every predicate agrees, and only SAME is signalled (PID-1) ----------------

def _shift(p: ProcessId, ticks: int) -> ProcessId:
    assert p.start_ticks is not None
    return replace(p, start_ticks=max(0, p.start_ticks + ticks))


MUTATIONS = {
    "itself": (lambda p, n: p, Verdict.SAME),
    "drifted": (lambda p, n: _shift(p, n % (2 * DRIFT + 1) - DRIFT), Verdict.SAME),
    "reused": (lambda p, n: _shift(p, GAP + n), Verdict.OTHER),
    "no start": (lambda p, n: replace(p, start_ticks=None), Verdict.UNKNOWN),
    "earlier boot": (lambda p, n: replace(p, boot_id=f"boot-{n}"), Verdict.OTHER),
    "sibling namespace": (lambda p, n: replace(p, pidns=str(int(p.pidns or 0) + 1 + n)), Verdict.UNKNOWN),
    "unstamped": (lambda p, n: replace(p, pidns=None), Verdict.UNKNOWN),
}


def _holder(p: ProcessId) -> str:
    return f"pid={p.pid}" + (f":pidns={p.pidns}" if p.pidns else "")


@pytest.mark.platforms("linux", "macos")
@settings(max_examples=30, deadline=None)
@given(mutation=st.sampled_from(sorted(MUTATIONS)), n=st.integers(0, 10**6))
def test_probes_and_signals_reach_only_the_recorded_incarnation(mutation: str, n: int) -> None:
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        live = ProcessId.read(child.pid)
        assert live is not None and live.start_ticks is not None
        assume(live.pidns is not None or mutation not in ("earlier boot", "sibling namespace", "unstamped"))
        mutate, expected = MUTATIONS[mutation]
        recorded = mutate(live, n)
        assert proc.verdict(recorded) is expected
        assert proc.pid_alive(recorded) is (expected is Verdict.SAME)
        assert not process_identity.holder_process_is_dead(_holder(recorded))  # it runs
        assert proc.send_signal(recorded, signal.SIGTERM) is (expected is Verdict.SAME)
        if expected is Verdict.SAME:
            assert child.wait(10) == -signal.SIGTERM
            return
        with pytest.raises(subprocess.TimeoutExpired):
            child.wait(0.05)  # a refused signal never reached it
        child.kill()
        os.waitid(os.P_PID, child.pid, os.WEXITED | os.WNOWAIT)  # exited, not reaped: a zombie
        assert ProcessId.read(child.pid) is None
        assert proc.verdict(live) is Verdict.OTHER
        assert not proc.pid_alive(live)
        assert not proc.send_signal(live, signal.SIGKILL)
        assert process_identity.holder_process_is_dead(_holder(live))
    finally:
        child.kill()
        child.wait()


# --- leases over real processes (GD-13, CRON-8, KB-4) ------------------------------------------

def _python(script: str, *args: str, **kwargs: Any) -> subprocess.Popen[str]:
    return subprocess.Popen([sys.executable, "-c", script, *args], cwd=ROOT, text=True, **kwargs)


def _record(owner: ProcessId) -> bytes:
    return json.dumps(LeaseRecord(owner, 1, time.time()).to_json()).encode()


_RACER = textwrap.dedent("""
    import os, random, signal, sys, time
    from hermes_core import proc
    path, log, go, seed, rounds, die = sys.argv[1:4] + [int(sys.argv[4]), int(sys.argv[5]), float(sys.argv[6])]
    rng = random.Random(seed)
    print("ready", flush=True)
    def note(text):
        fd = os.open(log, os.O_WRONLY | os.O_APPEND)
        os.write(fd, (text + "\\n").encode())
        os.close(fd)
    while not os.path.exists(go):
        time.sleep(0.001)
    for _ in range(rounds):
        lease = proc.acquire(path)
        if lease:
            note(f"enter {os.getpid()} {lease.token} {lease.record.acquired_at!r}")
            time.sleep(rng.random() * 0.03)
            note(f"exit {os.getpid()} {time.time()!r}")
            if rng.random() < die:
                os.kill(os.getpid(), signal.SIGKILL)  # dies holding: only the kernel frees it
            lease.release()
        time.sleep(rng.random() * 0.002)
""")


@pytest.mark.platforms("linux", "macos")
@settings(max_examples=10, deadline=None)
@given(racers=st.integers(2, 4), rounds=st.integers(1, 6), die=st.sampled_from([0.0, 0.3]), seed=st.integers(0, 2**16))
def test_racers_never_both_hold_and_tokens_only_grow(racers: int, rounds: int, die: float, seed: int) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path, log, go = (os.path.join(tmp, name) for name in ("bot-token", "log", "go"))
        Path(log).touch()
        procs = [_python(_RACER, path, log, go, str(seed + n), str(rounds), str(die), stdout=subprocess.PIPE)
                 for n in range(racers)]
        assert all(racer.stdout is not None and racer.stdout.readline() == "ready\n" for racer in procs)
        Path(go).touch()  # every racer is up: they start together
        assert all(racer.wait(60) in (0, -signal.SIGKILL) for racer in procs)
        # A hold runs from the lock (acquired_at is stamped right after it, before the slow publish)
        # to the exit note, written while still holding; a SIGKILLed holder is freed only later.
        holds, open_holds = [], {}
        for line in Path(log).read_text().splitlines():
            verb, pid, *rest = line.split()
            if verb == "enter":
                open_holds[pid] = (float(rest[1]), int(rest[0]))
            else:
                start, token = open_holds.pop(pid)
                holds.append((start, float(rest[0]), token, pid))
        assert holds and not open_holds
        holds.sort()
        for (_, end, token, pid), (start, _, later, other) in itertools.pairwise(holds):
            assert start >= end, f"{other} took the lease at {start} while {pid} held it until {end}"
            assert later > token, "a later holder got an older fencing token"


# Field values a hand edit or another version may leave: wrong types, out of range, huge.
_odd = st.one_of(st.none(), st.booleans(), st.integers(-2, 2**32), st.just(10**400), st.floats(allow_nan=False),
                 st.text(max_size=4), st.lists(st.integers(), max_size=2))

_HOLDER = textwrap.dedent("""
    import sys, time
    from hermes_core import proc
    lease = proc.acquire(sys.argv[1])
    print(lease.token if lease else "held", flush=True)
    time.sleep(60)
""")


@pytest.mark.platforms("linux", "macos")
@settings(max_examples=15, deadline=None)
@given(content=st.one_of(
    st.sampled_from([b"", b"{", b'{"owner": {"pid": 1', b"pid=1\n"]),
    st.binary(max_size=32),
    st.fixed_dictionaries({"owner": _odd | st.fixed_dictionaries({"pid": _odd, "start_ticks": _odd}),
                           "token": _odd, "acquired_at": _odd}).map(lambda v: json.dumps(v).encode()),
    st.builds(lambda: _record(ProcessId.current())),  # names a live process: this one
    st.just(_record(ProcessId(2**31 - 1))),  # names a process that does not exist
))
@example(content=b"")  # GD-13: racer A made the file but had not written it (status.py:1044-1052)
@example(content=b'{"owner": {"pid": 5}, "token": 3, "acquired_at": 1' + b"0" * 400 + b"}")  # no float holds it
def test_the_kernel_lock_alone_decides_who_holds(content: bytes) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "token.lock")
        holder = _python(_HOLDER, path, stdout=subprocess.PIPE)
        try:
            assert holder.stdout is not None and holder.stdout.readline().strip().isdigit()
            Path(path).write_bytes(content)  # a torn write, a stale writer's bytes, a legacy marker
            assert not proc.acquire(path), "a live holder's lease was taken"
            holder.kill()
            holder.wait()
            lease = proc.acquire(path)
            assert isinstance(lease, proc.Lease), "a dead holder's lease was not free at once"
            lease.release()
        finally:
            holder.kill()
            holder.wait()


_FORKER = textwrap.dedent("""
    import os, sys, time
    from hermes_core import proc
    lease = proc.acquire(sys.argv[1])
    for _ in range(int(sys.argv[2])):
        if os.fork() == 0:
            print(os.getpid(), flush=True)  # the after-fork hooks have run
            time.sleep(60)
            os._exit(0)
    time.sleep(60)
""")


@pytest.mark.platforms("linux", "macos")
@settings(max_examples=4, deadline=None)
@given(forks=st.integers(1, 3))
def test_a_forked_child_never_keeps_a_dead_holders_lease(forks: int) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "claim")
        holder = _python(_FORKER, path, str(forks), stdout=subprocess.PIPE)
        assert holder.stdout is not None
        children = [ProcessId.read(int(holder.stdout.readline())) for _ in range(forks)]
        try:
            assert not proc.acquire(path)
            holder.kill()
            holder.wait()
            assert all(c is not None and proc.pid_alive(c) for c in children)  # they outlive the holder
            lease = proc.acquire(path)
            assert isinstance(lease, proc.Lease), "a forked child kept its dead parent's lease"
            lease.release()
        finally:
            holder.kill()
            holder.wait()
            for c in children:
                if c is not None:
                    proc.send_signal(c, signal.SIGKILL)


_WORKER = textwrap.dedent("""
    import json, sys
    from hermes_core import proc
    path, lease = sys.argv[1], None
    for line in sys.stdin:
        verb, _, arg = line.strip().partition(" ")
        if verb == "acquire":
            got = proc.acquire(path)
            if got:
                lease, reply = got, {"lease": got.token}
            else:
                reply = {"held": None if got.record is None else got.record.owner.pid}
        elif verb == "release":
            lease.release()
            lease, reply = None, {}
        else:
            try:
                with proc.fence(path, int(arg)):
                    reply = {"fenced": True}
            except proc.Superseded:
                reply = {"fenced": False}
        print(json.dumps(reply), flush=True)
""")


class LeaseMachine(RuleBasedStateMachine):
    """Two worker processes and this one take, release and lose (SIGKILL; a new process takes the
    slot) one lease, while stale bytes land in its record and delegated writers present old tokens."""

    def __init__(self) -> None:
        super().__init__()
        self.tmp = tempfile.mkdtemp()
        self.path = os.path.join(self.tmp, "fire.claim")
        self.workers = [self._spawn() for _ in range(2)]
        self.local: proc.Lease | None = None
        self.holder: int | str | None = None  # a worker slot, "here", or nobody
        self.tokens: list[int] = []
        self.forged = False  # the record was overwritten since its holder published it

    def _spawn(self) -> subprocess.Popen[str]:
        return _python(_WORKER, self.path, stdin=subprocess.PIPE, stdout=subprocess.PIPE)

    def _ask(self, slot: int, line: str) -> dict:
        worker = self.workers[slot]
        assert worker.stdin is not None and worker.stdout is not None
        worker.stdin.write(line + "\n")
        worker.stdin.flush()
        return json.loads(worker.stdout.readline())

    def _holder_pid(self) -> int:
        return os.getpid() if self.holder == "here" else self.workers[int(self.holder or 0)].pid

    def _outcome(self, who: int | str, token: int | None, held_by: int | None) -> None:
        if token is not None:
            assert self.holder is None, f"{who} took the lease {self.holder} holds"
            assert token > max(self.tokens, default=0), "fencing token did not grow"
            self.holder, self.forged = who, False
            self.tokens.append(token)
            return
        assert self.holder is not None, "a lease nobody holds was refused"
        if not self.forged:
            assert held_by == self._holder_pid(), "Held named someone other than the holder"

    @rule(slot=st.integers(0, 1))
    def acquire(self, slot: int) -> None:
        reply = self._ask(slot, "acquire")
        self._outcome(slot, reply.get("lease"), reply.get("held"))

    @rule()
    def acquire_here(self) -> None:
        got = proc.acquire(self.path)
        if isinstance(got, proc.Lease):
            self._outcome("here", got.token, None)
            self.local = got
        else:
            self._outcome("here", None, None if got.record is None else got.record.owner.pid)

    @precondition(lambda self: self.holder is not None)
    @rule()
    def release(self) -> None:
        if self.holder == "here":
            assert self.local is not None
            self.local.release()
            self.local = None
        else:
            assert self._ask(int(self.holder or 0), "release") == {}
        self.holder = None

    @rule(slot=st.integers(0, 1))
    def kill(self, slot: int) -> None:
        self.workers[slot].kill()
        self.workers[slot].wait()
        self.workers[slot] = self._spawn()
        if self.holder == slot:
            self.holder = None

    @rule(content=st.sampled_from([b"", b"{", b"pid=1\n"]) | st.builds(lambda: _record(ProcessId.current())))
    def stale_bytes(self, content: bytes) -> None:
        Path(self.path).write_bytes(content)
        self.forged = True

    @rule(back=st.integers(0, 4), who=st.sampled_from([0, 1, "here"]))
    def fenced_write(self, back: int, who: int | str) -> None:
        if not self.tokens:
            return
        token = self.tokens[max(0, len(self.tokens) - 1 - back)]
        if who == "here":
            try:
                with proc.fence(self.path, token):
                    fenced = True
            except proc.Superseded:
                fenced = False
        else:
            fenced = self._ask(int(who), f"fence {token}")["fenced"]
        current = self.holder is not None and token == self.tokens[-1] and not self.forged
        assert fenced == current, f"fenced write with token {token}: {fenced}, holder {self.holder}"

    def teardown(self) -> None:
        if self.local is not None:
            self.local.release()
        for worker in self.workers:
            worker.kill()
            worker.wait()
        shutil.rmtree(self.tmp, ignore_errors=True)


LeaseMachine.TestCase.settings = settings(max_examples=20, stateful_step_count=25, deadline=None,
                                          suppress_health_check=[HealthCheck.too_slow])
TestLease = pytest.mark.platforms("linux", "macos")(LeaseMachine.TestCase)
