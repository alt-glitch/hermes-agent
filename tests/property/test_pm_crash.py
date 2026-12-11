"""PM-02, PM-03 and PM-07: the real store, install state and generation families, killed anywhere.

A `RuleBasedStateMachine` drives the real code in a temp dir against a local HTTP server: installs
and upgrades of tools, `pm gc`, venv-family builds, processes that boot from a generation and
exit. Any operation may be killed: it runs in a forked child that `os._exit`s (no cleanup, as
SIGKILL) at a generated count of filesystem-mutating calls. After every step:

- PM-02/PM-07: every entry `store.json` records exists and hashes to its recorded digest; the
  install state names only recorded, existing entries; a family's selection names a whole
  generation. A name that exists is whole.
- PM-03 safety: every generation a live process booted from still exists.
- Convergence: the same install run again (no kill) succeeds and selects the pinned entry.
- PM-03 reclaim: with no process running and the grace passed, one gc pass leaves only what is
  selected or referenced, and no scratch.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import threading
import warnings
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from hypothesis import HealthCheck, settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, precondition, rule

from pm import Target
from pm.disk.collect import collect
from pm.disk.fs import tree_digest, write_json
from pm.environments.generation import Family
from pm.environments.install import Session
from pm.layout import Layout

SRC = str(Path(__file__).resolve().parents[2] / "src")
TOOLS = {"ripgrep": "rg", "just": "just", "gh": "bin/gh"}
MUTATING = frozenset({"rename", "replace", "unlink", "rmdir", "mkdir", "write", "fsync", "open", "symlink",
                      "link", "ftruncate", "pwrite", "utime", "chmod", "makedirs"})


def tarball(name: str, version: str) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for relative, body in ((TOOLS[name], f"#!/bin/sh\necho {name} {version}\n"), ("README", version * 50)):
            data = body.encode()
            info = tarfile.TarInfo(f"{name}-{version}/{relative}")
            info.size, info.mode = len(data), 0o755
            tar.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


class Server:
    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        files = self.files

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                body = files.get(self.path)
                if body is None:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: object) -> None:
                del format, args

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def publish(self, name: str, version: str) -> tuple[str, str]:
        body = tarball(name, version)
        path = f"/{name}-{version}.tar.gz"
        self.files[path] = body
        return f"http://127.0.0.1:{self.httpd.server_port}{path}", hashlib.sha256(body).hexdigest()


def killed_at(budget: int, action: Callable[[], object]) -> bool:
    """Run *action* in a forked child that dies (no cleanup) at its *budget*-th filesystem call.
    True when the child was killed before finishing."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        pid = os.fork()
    if pid == 0:
        calls = 0

        def profile(_frame: object, event: str, arg: object) -> None:
            nonlocal calls
            if event == "c_call" and getattr(arg, "__name__", "") in MUTATING:
                calls += 1
                if calls >= budget:
                    os._exit(137)

        sys.setprofile(profile)
        try:
            action()
        except BaseException:
            os._exit(1)
        os._exit(0)
    _, status = os.waitpid(pid, 0)
    return os.waitstatus_to_exitcode(status) == 137


BOOT = """
import sys, time
sys.path.insert(0, {src!r})
from pathlib import Path
from pm.environments.generation import Family
found = Family(Path(sys.argv[1])).boot()
print(found[0].id if found else "", flush=True)
time.sleep(600)
"""


class Machine(RuleBasedStateMachine):
    @initialize()
    def start(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.server = Server()
        (root / "checkout").mkdir()
        self.layout = Layout(checkout=root / "checkout", home=root / "home", root=root / "home",
                             store=root / "store", state=root / "home" / "installs" / "k1",
                             lock_file=root / "lock.json", mirror_file=root / "no-mirror.json",
                             target=Target.LINUX_X64, environ={})
        self.versions: dict[str, str] = {}
        self.booted: list[tuple[subprocess.Popen[str], str]] = []
        self._pin("ripgrep", "1.0")

    def teardown(self) -> None:
        for child, _ in self.booted:
            child.kill()
            child.wait()
        self.server.httpd.shutdown()
        self.tmp.cleanup()

    def _pin(self, name: str, version: str) -> None:
        self.versions[name] = version
        packages = {}
        for tool, ver in self.versions.items():
            url, sha = self.server.publish(tool, ver)
            packages[tool] = {"version": ver, "artifacts": {"linux-x64": {"url": url, "sha256": sha}}}
        write_json(self.layout.lock_file, {"schema": 1, "packages": packages})

    def _install(self, name: str) -> None:
        session = Session(self.layout, say=lambda _line: None)
        with session.lock_install() as lease:
            session.install_tool(lease, name, None)

    # --- rules ---------------------------------------------------------------------------------

    @rule(name=st.sampled_from(sorted(TOOLS)), version=st.sampled_from(["1.0", "2.0", "2.1"]),
          kill=st.none() | st.integers(min_value=1, max_value=130))
    def install(self, name: str, version: str, kill: int | None) -> None:
        self._pin(name, version)
        if kill is not None and killed_at(kill, lambda: self._install(name)):
            self._check_records()
        self._install(name)  # converges from whatever the kill left
        session = Session(self.layout, say=lambda _line: None)
        state, records = session.state_dir.read(), session.store.read()
        assert session.current_entry(name, state, records) is not None

    @rule(kill=st.none() | st.integers(min_value=1, max_value=60))
    def gc(self, kill: int | None) -> None:
        if kill is not None and killed_at(kill, lambda: collect(self.layout, say=lambda _line: None)):
            return
        collect(self.layout, say=lambda _line: None)

    @rule(kill=st.none() | st.integers(min_value=1, max_value=40))
    def build_generation(self, kill: int | None) -> None:
        family = Family(self.layout.venv_family)

        def build() -> None:
            with family.acquire() as lease:
                path = family.begin(lease)
                (path / "venv").mkdir()
                (path / "venv" / "marker").write_text(path.name)
                family.commit(lease, path, {"inputs": path.name, "abi": "x"})

        if kill is not None and killed_at(kill, build):
            return
        build()

    @precondition(lambda self: Family(self.layout.venv_family).selected() is not None and len(self.booted) < 3)
    @rule()
    def a_process_boots(self) -> None:
        child = subprocess.Popen([sys.executable, "-c", BOOT.format(src=SRC), str(self.layout.venv_family)],
                                 stdout=subprocess.PIPE, text=True)
        gen_id = child.stdout.readline().strip() if child.stdout else ""
        assert gen_id, "a selected generation must boot"
        self.booted.append((child, gen_id))

    @precondition(lambda self: bool(self.booted))
    @rule(data=st.data())
    def a_process_exits(self, data: st.DataObject) -> None:
        child, _ = self.booted.pop(data.draw(st.integers(0, len(self.booted) - 1)))
        child.kill()
        child.wait()

    @rule()
    def the_grace_passes(self) -> None:
        family = Family(self.layout.venv_family)
        selection = family.selection()
        if selection.generation is not None:
            with family.acquire() as lease:
                write_json(family.root / "selected.json",
                           selection._replace(token=lease.token,
                                   retired={k: v - 7200 for k, v in selection.retired.items()}).to_json())

    # --- invariants ----------------------------------------------------------------------------

    def _check_records(self) -> None:
        records = Session(self.layout, say=lambda _line: None).store.read()
        for entry in records.entries.values():
            path = self.layout.store / entry.name
            assert path.is_dir(), f"recorded {entry.name} is missing"
            assert tree_digest(path) == entry.digest, f"recorded {entry.name} is torn"

    @invariant()
    def recorded_entries_are_whole(self) -> None:
        if hasattr(self, "layout"):
            self._check_records()

    @invariant()
    def the_install_state_names_only_recorded_entries(self) -> None:
        if not hasattr(self, "layout"):
            return
        session = Session(self.layout, say=lambda _line: None)
        records = session.store.read()
        for name, entry in session.state_dir.read().tools.items():
            assert entry in records.entries and (self.layout.store / entry).is_dir(), (name, entry)

    @invariant()
    def selected_and_booted_generations_exist(self) -> None:
        if not hasattr(self, "layout"):
            return
        family = Family(self.layout.venv_family)
        selection = family.selection()
        if selection.generation is not None:
            assert family.generation(selection.generation) is not None, "selection names a torn generation"
        for child, gen_id in self.booted:
            assert child.poll() is None
            assert (family.root / gen_id / "venv" / "marker").read_text() == gen_id

    @invariant()
    def with_nothing_running_one_gc_reclaims_everything_unused(self) -> None:
        if not hasattr(self, "layout") or self.booted:
            return
        probe = Path(self.tmp.name) / "probe"
        if probe.exists():
            import shutil

            shutil.rmtree(probe)
        import shutil

        shutil.copytree(self.tmp.name, probe, symlinks=True, ignore=shutil.ignore_patterns("probe"))
        layout = Layout(checkout=probe / "checkout", home=probe / "home", root=probe / "home", store=probe / "store",
                        state=probe / "home" / "installs" / "k1", lock_file=probe / "lock.json",
                        mirror_file=probe / "no-mirror.json", target=Target.LINUX_X64, environ={})
        _rebase(layout, Path(self.tmp.name), probe)
        Family(layout.venv_family).collect(grace=0)
        collect(layout, say=lambda _line: None)
        family = Family(layout.venv_family)
        left = {p.name for p in family.root.iterdir()} if family.root.is_dir() else set()
        selected = family.selection().generation
        assert left <= {selected, "selected.json", ".lock", "leases"}, left
        state = Session(layout, say=lambda _line: None).state_dir.read()
        store = {p.name for p in layout.store.iterdir()} if layout.store.is_dir() else set()
        assert store <= set(state.tools.values()) | {"store.json", ".lock", ".downloads"}, store
        shutil.rmtree(probe)


def _rebase(layout: Layout, old: Path, new: Path) -> None:
    """Point the copied store's user records at the copied install dir."""
    record = layout.store / "store.json"
    if record.exists():
        record.write_text(record.read_text().replace(str(old), str(new)))
    state = layout.state / "state.json"
    if state.exists():
        state.write_text(json.dumps({**json.loads(state.read_text()), "checkout": str(layout.checkout)}))


Machine.TestCase.settings = settings(max_examples=30, stateful_step_count=14, deadline=None,
                                     suppress_health_check=[HealthCheck.too_slow, HealthCheck.filter_too_much])
TestCrashes = Machine.TestCase


def test_every_kill_point_of_an_upgrade_and_its_gc_leaves_whole_records() -> None:
    """Exhaustive over kill points rather than sampled: an upgrade of one tool, killed at its
    k-th filesystem call for every k, then the gc that retires the old entry, killed likewise."""
    machine = Machine()
    machine.start()
    try:
        machine._install("ripgrep")
        machine._pin("ripgrep", "2.0")
        for k in range(1, 400):
            if not killed_at(k, lambda: machine._install("ripgrep")):
                break
            machine._check_records()
            machine.the_install_state_names_only_recorded_entries()
        for k in range(1, 400):
            machine._pin("ripgrep", "3.0" if k % 2 else "2.0")
            machine._install("ripgrep")
            if not killed_at(k, lambda: collect(machine.layout, say=lambda _line: None)):
                break
            machine._check_records()
            machine.the_install_state_names_only_recorded_entries()
    finally:
        machine.teardown()


def test_gc_keeps_a_superseded_generation_while_a_process_runs_from_it() -> None:
    """The PM-03 sequence: boot from A, select B, let the grace pass, gc; A stays until the
    process exits, then the next gc reclaims it."""
    machine = Machine()
    machine.start()
    try:
        machine.build_generation(None)
        machine.a_process_boots()
        running = machine.booted[0][1]
        machine.build_generation(None)
        machine.the_grace_passes()
        collect(machine.layout, say=lambda _line: None)
        machine.selected_and_booted_generations_exist()
        machine.a_process_exits(_Pick(0))
        collect(machine.layout, say=lambda _line: None)
        assert not (machine.layout.venv_family / running).exists()
    finally:
        machine.teardown()


class _Pick:
    """Stands in for hypothesis's data object in a hand-written sequence."""

    def __init__(self, value: int) -> None:
        self.value = value

    def draw(self, _strategy: object) -> int:
        return self.value
