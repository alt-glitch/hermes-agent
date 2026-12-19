"""PP-03: a deleted or renamed profile home is never brought back by a writer still holding it.

The machine runs create, delete (finished and interrupted), rename and late steps of other
processes' deletes against one real root, while writers that captured a home earlier, in any
spelling, keep calling `Home.mkdir`, including from inside the delete and rename themselves.
After every step a profile directory exists only if the model says the name is alive or its
delete is unfinished.
"""

import errno
import os
import shutil
import sys
import tempfile
from pathlib import Path

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from hypothesis.stateful import Bundle, RuleBasedStateMachine, invariant, rule

from hermes.core.home import (
    Home,
    ProfileExists,
    ProfileId,
    ProfileMissing,
    ProfileRetired,
    ProfileState,
    ProfileStore,
    make_dir,
    refuses_mkdir,
)

NAMES = ["a", "b", "c"]
names = st.sampled_from(NAMES)
subdirs = st.sampled_from([("logs",), ("cron", "output"), ("cache", "x", "y"), ("sessions",)])


class Interrupted(Exception):
    pass


_GUARDED: list[Path] = []


def _retired_home_guard(event: str, args: tuple) -> None:
    if event == "os.mkdir" and _GUARDED and refuses_mkdir(os.fsdecode(args[0]), _GUARDED[-1]):
        raise FileNotFoundError(errno.ENOENT, "retired profile home", args[0])


sys.addaudithook(_retired_home_guard)  # inert unless a raw-writer step is running


def _build(staging: Path) -> None:
    (staging / "config.yaml").write_text("model: {}\n")


class ProfileLifecycle(RuleBasedStateMachine):
    homes = Bundle("homes")

    def __init__(self) -> None:
        super().__init__()
        self.base = Path(tempfile.mkdtemp(prefix="pp03-"))
        self.root = self.base / "root"
        self.root.mkdir()
        (self.base / "link").symlink_to(self.root)
        self.store = ProfileStore(self.root)
        self.alive: set[str] = set()
        self.unfinished: set[str] = set()
        self.retired: set[str] = set()  # deleted or renamed away, not created since

    def teardown(self) -> None:
        shutil.rmtree(self.base, ignore_errors=True)

    def _spellings(self, name: str) -> list[str]:
        return [f"{self.root}/profiles/{name}", f"{self.base}/link/profiles/{name}/",
                f"{self.root}/profiles/zz/../{name}", f"{self.root}//profiles/./{name}"]

    def _write_must_fail(self, home: Home, sub: tuple[str, ...]) -> None:
        try:
            home.mkdir(*sub)
        except ProfileRetired:
            return
        raise AssertionError(f"a writer rebuilt {home.path / os.path.join(*sub)} during its delete or rename")

    @rule(target=homes, name=names, spelling=st.integers(0, 3))
    def capture(self, name: str, spelling: int) -> Home:
        return Home.at(self._spellings(name)[spelling])

    @rule(name=names)
    def create(self, name: str) -> None:
        try:
            self.store.create(ProfileId.parse(name), _build)
        except ProfileExists:
            assert name in self.alive | self.unfinished
            return
        assert name not in self.alive | self.unfinished
        self.alive.add(name)
        self.retired.discard(name)

    @rule(name=names)
    def create_that_fails(self, name: str) -> None:
        def broken(staging: Path) -> None:
            _build(staging)
            raise Interrupted

        try:
            self.store.create(ProfileId.parse(name), broken)
        except (ProfileExists, Interrupted):
            return
        raise AssertionError("a failing build published a home")

    @rule(name=names, writer=homes, sub=subdirs)
    def delete(self, name: str, writer: Home, sub: tuple[str, ...]) -> None:
        def stale_writer_races(_home: Home) -> None:
            if writer.profile.name == name:
                self._write_must_fail(writer, sub)

        try:
            self.store.delete(ProfileId.parse(name), prepare=stale_writer_races)
        except ProfileMissing:
            assert name not in self.alive | self.unfinished
            return
        self.alive.discard(name)
        self.unfinished.discard(name)
        self.retired.add(name)

    @rule(name=names)
    def delete_interrupted(self, name: str) -> None:
        def interrupt(_home: Home) -> None:
            raise Interrupted

        try:
            self.store.delete(ProfileId.parse(name), prepare=interrupt)
        except ProfileMissing:
            assert name not in self.alive | self.unfinished
            return
        except Interrupted:
            self.alive.discard(name)
            self.unfinished.add(name)

    @rule(old=names, new=names, writer=homes, sub=subdirs)
    def rename(self, old: str, new: str, writer: Home, sub: tuple[str, ...]) -> None:
        def stale_writer_races(_home: Home) -> None:
            if writer.profile.name == old:
                self._write_must_fail(writer, sub)

        if old == new:
            return
        try:
            self.store.rename(ProfileId.parse(old), ProfileId.parse(new), prepare=stale_writer_races)
        except ProfileMissing:
            assert old not in self.alive | self.unfinished
            return
        except ProfileExists:
            assert new in self.alive | self.unfinished
            return
        assert new not in self.alive | self.unfinished
        self.alive.discard(old)
        self.unfinished.discard(old)  # an unfinished delete is kept by renaming it
        self.retired.add(old)
        self.alive.add(new)
        self.retired.discard(new)

    @rule(name=names)
    def late_delete_finish(self, name: str) -> None:
        """Another process's delete of an earlier incarnation records its finish now."""
        self.store._record_finished(ProfileId.parse(name))

    @rule(writer=homes, sub=subdirs)
    def stale_write(self, writer: Home, sub: tuple[str, ...]) -> None:
        name = writer.profile.name
        try:
            made = writer.mkdir(*sub)
        except ProfileRetired:
            assert name not in self.alive
            return
        assert name in self.alive
        assert made.is_dir()

    @rule(writer=homes, sub=subdirs, spelling=st.integers(0, 3), via_path=st.booleans())
    def stale_raw_mkdir(self, writer: Home, sub: tuple[str, ...], spelling: int, via_path: bool) -> None:
        """A writer that still calls `os.makedirs` or `Path.mkdir(parents=True)` on a spelled path:
        the audit hook below stands in for the facade's and asks `refuses_mkdir` on every mkdir."""
        name = writer.profile.name
        target = os.path.join(self._spellings(name)[spelling], *sub)
        _GUARDED.append(self.root)
        try:
            Path(target).mkdir(parents=True, exist_ok=True) if via_path else os.makedirs(target, exist_ok=True)
        except FileNotFoundError:
            assert name in self.retired
            return
        finally:
            _GUARDED.pop()
            shutil.rmtree(self.root / "profiles" / "zz", ignore_errors=True)  # `zz/..` spellings make zz
        assert name not in self.retired
        if name not in self.alive | self.unfinished:  # a name never created: no record, nothing to keep
            assert self.store.state(ProfileId.parse(name)) is ProfileState.SHELL
            shutil.rmtree(self.root / "profiles" / name)

    @invariant()
    def no_home_without_its_name(self) -> None:
        for name in NAMES:
            exists = os.path.lexists(self.root / "profiles" / name)
            assert exists == (name in self.alive | self.unfinished), (name, exists, self.alive, self.unfinished)
            state = self.store.state(ProfileId.parse(name))
            if name in self.alive:
                assert state is ProfileState.LIVE
            if name in self.unfinished:
                assert state is ProfileState.DELETE_INCOMPLETE
            if name in self.retired:
                assert state is ProfileState.RETIRED
        assert [p.name for p in self.store.profiles()] == sorted(self.alive)


ProfileLifecycle.TestCase.settings = settings(max_examples=150, stateful_step_count=30, deadline=None,
                                              suppress_health_check=[HealthCheck.too_slow])
test_a_retired_profile_home_stays_retired = ProfileLifecycle.TestCase


@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(subdirs, st.integers(0, 3))
def test_a_delete_that_lands_while_mkdir_walks_never_brings_the_home_back(parts: tuple[str, ...], at: int) -> None:
    """`Home.mkdir` makes the leaf first and climbs only to the home: a delete that lands before
    any of its directory creations leaves the home gone, whatever was made before (PP-03)."""
    with tempfile.TemporaryDirectory() as tmp:
        store = ProfileStore(Path(tmp))
        home = store.create(ProfileId("a"), _build)
        calls: list[str] = []

        def make(path: str) -> None:
            calls.append(path)
            if len(calls) == at + 1:
                store.delete(ProfileId("a"))
            make_dir(path)

        try:
            home.mkdir(*parts, make=make)
        except (ProfileRetired, FileNotFoundError):
            pass
        if len(calls) > at:
            assert not home.path.exists()


def test_a_name_another_publish_takes_mid_rename_is_refused_and_left_alone(tmp_path: Path) -> None:
    """A create landing between the rename's check and its move: the rename is refused, the winner's home holds
    only its own files (never the old profile nested inside), and the old profile keeps its name (`main`
    427b87092c: `shutil.move` moved a profile INTO the winner and reported success)."""
    store = ProfileStore(tmp_path)
    store.create(ProfileId("work"), _build)

    def racing_create(_home: Home) -> None:
        store.create(ProfileId("job"), lambda staging: (staging / "winner.txt").write_text("mine\n"))

    try:
        store.rename(ProfileId("work"), ProfileId("job"), prepare=racing_create)
    except ProfileExists:
        pass
    else:
        raise AssertionError("the rename onto a name another publish took was not refused")
    assert sorted(p.name for p in (tmp_path / "profiles" / "job").iterdir()) == ["winner.txt"]
    assert store.state(ProfileId("work")) is ProfileState.LIVE
