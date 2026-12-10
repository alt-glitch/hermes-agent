"""TS04: a shared state file keeps every entry its writer did not touch, and a damaged file is
never read as empty.

Two writers (the CLI and the desktop, each with its own store object), the operator's hand edits
and corruption interleave on the hub's ``lock.json`` and the skills ``.usage.json``. After every
step the file holds exactly what a per-key last-writer-wins model says; while the file is corrupt
every writer refuses and the bytes stay as the operator left them.
"""

import json
import os
import shutil
import tempfile
from pathlib import Path

from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, precondition, rule

from tools import skill_usage
from tools.skills_hub import HubLockFile
from utils.store import StoreUnreadable

_NAMES = st.sampled_from(["alpha", "beta", "gamma", "delta"])
_WRITERS = st.sampled_from([0, 1])
_GARBAGE = st.sampled_from([b"", b"{", b'{"installed": ', b"[]", b"null", b"\xff\xfe{}", b'"text"'])


class SharedStateFiles(RuleBasedStateMachine):
    def __init__(self):
        super().__init__()
        self.root = Path(tempfile.mkdtemp(prefix="ts04-"))
        self.saved_home = os.environ.get("HERMES_HOME")
        os.environ["HERMES_HOME"] = str(self.root)
        (self.root / "skills").mkdir()
        self.lock_path = self.root / "skills" / ".hub" / "lock.json"
        self.usage_path = self.root / "skills" / ".usage.json"
        self.hub = [HubLockFile(self.lock_path), HubLockFile(self.lock_path)]
        self.installed: dict[str, str] = {}  # model: name -> identifier
        self.locked: dict[str, bool] = {}  # model: name -> locked flag
        self.corrupt: dict[Path, bytes] = {}  # file -> bytes the operator left in it

    def teardown(self):
        if self.saved_home is None:
            os.environ.pop("HERMES_HOME", None)
        else:
            os.environ["HERMES_HOME"] = self.saved_home
        shutil.rmtree(self.root, ignore_errors=True)

    # --- writers -----------------------------------------------------------------------------
    @rule(writer=_WRITERS, name=_NAMES, tag=st.integers(0, 9))
    def install(self, writer, name, tag):
        identifier = f"owner/repo/{name}@{tag}"
        try:
            self.hub[writer].record_install(
                name=name, source="github", identifier=identifier, trust_level="community",
                scan_verdict="safe", skill_hash="sha256:0", install_path=name, files=["SKILL.md"])
        except StoreUnreadable:
            assert self.lock_path in self.corrupt
            return
        assert self.lock_path not in self.corrupt
        self.installed[name] = identifier

    @rule(writer=_WRITERS, name=_NAMES)
    def uninstall(self, writer, name):
        try:
            self.hub[writer].record_uninstall(name)
        except StoreUnreadable:
            assert self.lock_path in self.corrupt
            return
        assert self.lock_path not in self.corrupt
        self.installed.pop(name, None)

    @rule(name=_NAMES, locked=st.booleans())
    def lock_skill(self, name, locked):
        landed = skill_usage.set_locked(name, locked)
        assert landed is (self.usage_path not in self.corrupt)
        if landed:
            self.locked[name] = locked

    @rule(name=_NAMES)
    def forget_skill(self, name):
        skill_usage.forget(name)
        if self.usage_path not in self.corrupt:
            self.locked.pop(name, None)

    # --- the operator ------------------------------------------------------------------------
    @precondition(lambda self: self.lock_path not in self.corrupt)
    @rule(name=_NAMES, tag=st.integers(10, 19), remove=st.booleans())
    def hand_edit_lock(self, name, tag, remove):
        data = json.loads(self.lock_path.read_text()) if self.lock_path.exists() else {"installed": {}}
        if remove:
            data["installed"].pop(name, None)
            self.installed.pop(name, None)
        else:
            data["installed"][name] = {"identifier": f"by-hand/{name}@{tag}", "note": "operator"}
            self.installed[name] = f"by-hand/{name}@{tag}"
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        self.lock_path.write_text(json.dumps(data))

    @precondition(lambda self: self.usage_path not in self.corrupt)
    @rule(name=_NAMES, locked=st.booleans())
    def hand_edit_usage(self, name, locked):
        data = json.loads(self.usage_path.read_text()) if self.usage_path.exists() else {}
        data[name] = {"locked": locked, "note": "operator"}
        self.locked[name] = locked
        self.usage_path.write_text(json.dumps(data))

    @rule(which=st.booleans(), garbage=_GARBAGE)
    def corrupt_file(self, which, garbage):
        path = self.lock_path if which else self.usage_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(garbage)
        self.corrupt[path] = garbage

    @precondition(lambda self: self.corrupt)
    @rule(data=st.data())
    def repair(self, data):
        path = data.draw(st.sampled_from(sorted(self.corrupt)))
        del self.corrupt[path]
        if path == self.lock_path:
            path.write_text(json.dumps({"version": 1, "installed": {}}))
            self.installed.clear()
        else:
            path.write_text("{}")
            self.locked.clear()

    # --- what the files hold -----------------------------------------------------------------
    @invariant()
    def files_match_the_model(self):
        for path, garbage in self.corrupt.items():
            assert path.read_bytes() == garbage
        if self.lock_path not in self.corrupt and self.lock_path.exists():
            installed = json.loads(self.lock_path.read_text())["installed"]
            assert {name: row["identifier"] for name, row in installed.items()} == self.installed
        if self.usage_path not in self.corrupt and self.usage_path.exists():
            usage = json.loads(self.usage_path.read_text())
            assert {name: rec["locked"] for name, rec in usage.items() if "locked" in rec} == self.locked
        if self.usage_path in self.corrupt:
            for name in ("alpha", "beta"):
                try:
                    skill_usage.is_locked(name)
                except StoreUnreadable:
                    continue
                raise AssertionError("a damaged usage record read as 'not locked'")


SharedStateFiles.TestCase.settings = settings(max_examples=80, stateful_step_count=25, deadline=None)
test_shared_state_files = SharedStateFiles.TestCase
