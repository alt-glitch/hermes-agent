"""Plugin lifecycle on a profile's disk (`hermes.plugins` install, update, remove, enable, disable, repair).

Invariant: after any interleaving of install, update, remove, enable, disable, a crash at any step of any
of them followed by `repair()`, and plugins that fail (a manifest that does not parse, code that raises
on import), the profile is consistent and every other plugin is untouched:
- what `Plugins.open` lists is exactly the model: the installed ids, each at its version, enabled as the
  last enable/disable left it;
- an install record exists exactly for the installed directories, and no staging folder is left;
- an operation on one plugin leaves every other plugin's tree, record row and on/off state as they were;
- an enabled plugin's code answers with its own version; one whose code raises answers `Failed`, and its
  failure never changes what any other plugin answers (TS16).
A crash leaves the old state or the new one, never a third.

Found by this test: a process that activated a plugin again after an update got the old module back from
`sys.modules`, because the import name depended only on the directory (now it names the installed copy).
"""

import hashlib
import os
import shutil
import tempfile
from pathlib import Path

import pytest
from hermes_plugin import Ref
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, precondition, rule

from hermes.core.home import Home
from hermes.plugins import Failed, PluginOpError, Plugins, Source, State
from hermes.plugins.installation import ops
from hermes.plugins.installation import records as _records
from hermes.plugins.runtime.discover import STAGING_PREFIXES, Origin

IDS = ("alpha", "beta", "gamma")
STEPS = ("staged", "aside", "swapped", "recorded", "listed")


class Crash(Exception):
    pass


def write_plugin(where: Path, plugin_id: str, version: int, kind: str) -> None:
    """A plugin tree: `good`, `bad-manifest` (does not parse) or `raises` (its module raises on import)."""
    shutil.rmtree(where, ignore_errors=True)
    where.mkdir(parents=True)
    api = '"x"' if kind == "bad-manifest" else "1"
    (where / "plugin.toml").write_text(
        f'[plugin]\nid = "{plugin_id}"\nname = "{plugin_id}"\nversion = "{version}"\napi = {api}\n\n'
        f'[[tool]]\nname = "{plugin_id}_v"\ndescription = "version"\nhandler = "code:version"\n'
        '[tool.parameters]\ntype = "object"\n')
    body = "raise RuntimeError('broken on import')\n" if kind == "raises" else ""
    (where / "code.py").write_text(f"{body}def version(*args):\n    return '{plugin_id}-{version}'\n")


def tree_digest(path: Path) -> str:
    h = hashlib.sha256()
    for dirpath, dirnames, filenames in sorted(os.walk(path)):
        dirnames[:] = sorted(d for d in dirnames if d != "__pycache__")
        for name in sorted(filenames):
            h.update(name.encode() + (Path(dirpath) / name).read_bytes())
    return h.hexdigest()


@pytest.mark.parametrize("managed", [True, False])
@pytest.mark.parametrize("interrupted", ["before-aside", "before-replace", "during-repair"])
def test_update_interrupted_around_rename_keeps_old_provenance(
    tmp_path: Path, managed: bool, interrupted: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    home = Home.at(tmp_path / "home")
    home.path.mkdir()
    root = home.path / "plugins"
    target = root / "alpha-beta"
    if managed:
        write_plugin(tmp_path / "old", target.name, 1, "good")
        ops.install(home, Source("path", str(tmp_path / "old")))
    else:
        write_plugin(target, target.name, 1, "good")
    expected = tree_digest(target), _records.read(root)
    write_plugin(tmp_path / "new", target.name, 2, "good")
    replace = os.replace

    def interrupt(src: Path, dst: Path) -> None:
        if (src == target if interrupted == "before-aside" else dst == target):
            raise Crash("rename interrupted")
        replace(src, dst)

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", interrupt)
        with pytest.raises(Crash):
            ops.install(home, Source("path", str(tmp_path / "new")), force=True)
        if interrupted == "during-repair":
            with pytest.raises(Crash):
                ops.repair(home)
    ops.repair(home)
    assert (tree_digest(target), _records.read(root)) == expected
    assert ops.repair(home) == []


class Lifecycle(RuleBasedStateMachine):
    @initialize()
    def start(self) -> None:
        self.base = Path(tempfile.mkdtemp(prefix="plugins-lifecycle-"))
        (self.base / "home").mkdir()
        self.home = Home.at(self.base / "home")
        self.installed: dict[str, tuple[int, str]] = {}   # id -> (version, kind)
        self.enabled: set[str] = set()
        self.versions = dict.fromkeys(IDS, 0)

    def teardown(self) -> None:
        shutil.rmtree(self.base, ignore_errors=True)

    def source(self, plugin_id: str, kind: str) -> Source:
        self.versions[plugin_id] += 1
        where = self.base / "src" / plugin_id
        write_plugin(where, plugin_id, self.versions[plugin_id], kind)
        return Source("path", str(where))

    def snapshot(self, but: str) -> dict[str, tuple[str, object, bool]]:
        root = self.home.path / "plugins"
        records = _records.read(root)
        lists = Plugins.open(self.home, {}).entries
        on = {e.id for e in lists if e.state is State.ENABLED}
        return {pid: (tree_digest(root / pid), records.get(pid), pid in on)
                for pid in self.installed if pid != but}

    def guarded(self, plugin_id: str, action, crash_at: str | None) -> bool:  # type: ignore[no-untyped-def]
        """Run *action* (crashing at step *crash_at* when given), then repair; True when it completed."""
        before = self.snapshot(plugin_id)

        def step(name: str) -> None:
            if name == crash_at:
                raise Crash(name)

        completed = True
        try:
            action(step)
        except (Crash, PluginOpError):
            completed = False
        ops.repair(self.home)
        assert self.snapshot(plugin_id) == before, "an operation on one plugin changed another"
        return completed

    @rule(plugin_id=st.sampled_from(IDS), kind=st.sampled_from(["good", "good", "raises", "bad-manifest"]),
          crash_at=st.none() | st.sampled_from(STEPS))
    def install(self, plugin_id: str, kind: str, crash_at: str | None) -> None:
        source = self.source(plugin_id, kind)
        done = self.guarded(plugin_id, lambda step: ops.install(self.home, source, step=step), crash_at)
        if kind == "bad-manifest" or plugin_id in self.installed:
            assert not done
            return
        if done:
            self.installed[plugin_id] = (self.versions[plugin_id], kind)
        else:
            self.settle(plugin_id, kind)

    @precondition(lambda self: bool(self.installed))
    @rule(data=st.data(), kind=st.sampled_from(["good", "raises", "bad-manifest"]),
          crash_at=st.none() | st.sampled_from(STEPS))
    def update(self, data: st.DataObject, kind: str, crash_at: str | None) -> None:
        plugin_id = data.draw(st.sampled_from(sorted(self.installed)))
        self.source(plugin_id, kind)
        done = self.guarded(plugin_id, lambda step: ops.update(self.home, plugin_id, step=step), crash_at)
        if kind == "bad-manifest":
            assert not done
        elif done:
            self.installed[plugin_id] = (self.versions[plugin_id], kind)
        else:
            assert (self.home.path / "plugins" / plugin_id).is_dir(), "a failed update lost the plugin"
            self.settle(plugin_id, kind)

    def settle(self, plugin_id: str, kind: str) -> None:
        """After a crash the plugin is either as before or as the operation would have left it."""
        path = self.home.path / "plugins" / plugin_id / "plugin.toml"
        if not path.exists():
            self.installed.pop(plugin_id, None)
            self.enabled.discard(plugin_id)
            return
        version = int(path.read_text().split('version = "')[1].split('"')[0])
        assert version in (self.installed.get(plugin_id, (None,))[0], self.versions[plugin_id])
        if version == self.versions[plugin_id]:
            self.installed[plugin_id] = (version, kind)

    @precondition(lambda self: bool(self.installed))
    @rule(data=st.data(), crash_at=st.none() | st.sampled_from(STEPS))
    def remove(self, data: st.DataObject, crash_at: str | None) -> None:
        plugin_id = data.draw(st.sampled_from(sorted(self.installed)))
        done = self.guarded(plugin_id, lambda step: ops.remove(self.home, plugin_id, step=step), crash_at)
        gone = not (self.home.path / "plugins" / plugin_id).exists()
        assert gone == done or (not done and gone)
        if gone:
            self.installed.pop(plugin_id)
            self.enabled.discard(plugin_id)

    @rule(plugin_id=st.sampled_from(IDS), on=st.booleans())
    def toggle(self, plugin_id: str, on: bool) -> None:
        action = ops.enable if on else ops.disable
        done = self.guarded(plugin_id, lambda step: action(self.home, plugin_id), None)
        assert done == (plugin_id in self.installed)
        if done:
            (self.enabled.add if on else self.enabled.discard)(plugin_id)

    @invariant()
    def listing_is_the_model(self) -> None:
        if not hasattr(self, "home"):
            return
        plugins = Plugins.open(self.home, {})
        bundled = {e.id: e.state for e in plugins.entries if e.origin is Origin.BUNDLED}
        assert bundled == {"disk-cleanup": State.NOT_ENABLED, "security-guidance": State.NOT_ENABLED}
        listed = {e.id: e for e in plugins.entries if e.origin is not Origin.BUNDLED}
        assert set(listed) == set(self.installed)
        for plugin_id, (version, _kind) in self.installed.items():
            entry = listed[plugin_id]
            assert entry.manifest is not None and entry.manifest.version == str(version)
            assert (entry.state is State.ENABLED) == (plugin_id in self.enabled)
        root = self.home.path / "plugins"
        assert set(_records.read(root)) == set(self.installed)
        leftovers = [n for n in os.listdir(root) if (n.startswith(STAGING_PREFIXES) and (root / n).is_dir())
                     or n.startswith(".intent-")] if root.exists() else []
        assert not leftovers, leftovers

    @invariant()
    def each_plugin_answers_for_itself(self) -> None:
        if not hasattr(self, "home"):
            return
        plugins = Plugins.open(self.home, {})
        try:
            for entry in plugins.enabled:
                answer = plugins.call(entry.id, Ref("code", "version"))
                version, kind = self.installed[entry.id]
                if kind == "raises":
                    assert isinstance(answer, Failed) and "broken on import" in answer.reason
                else:
                    assert answer == f"{entry.id}-{version}"
        finally:
            plugins.close()


Lifecycle.TestCase.settings = settings(max_examples=40, stateful_step_count=14, deadline=None)
test_plugin_lifecycle = Lifecycle.TestCase
