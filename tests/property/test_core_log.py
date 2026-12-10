"""Log sinks (LOG-1), redaction on every line, and session tags: each record is written exactly
once, to its own home's files or to the process home's when its home cannot hold logs; a deleted
home is never recreated; the formatter (redaction) runs on every line with the record's home
bound; a line's session tag is the emitting thread's."""

from __future__ import annotations

import contextlib
import logging
import re
import shutil
import string
import tempfile
import threading
from collections.abc import Generator
from pathlib import Path

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, precondition, rule

from hermes.core import log
from hermes.core.home import Home, ProfileId, ProfileStore, Tomb, bind, bound

KINDS = ("agent.log", "errors.log")
ID = re.compile(r"rec-(\d+)")


def _files(max_bytes: int, backups: int) -> tuple[log.LogFile, ...]:
    return (log.LogFile("agent.log", logging.INFO, max_bytes, backups),
            log.LogFile("errors.log", logging.WARNING, max_bytes, backups))


def _tree(base: Path) -> dict[str, Path]:
    """Process root R with profiles a and b, another Hermes root S, and L, a link to R."""
    for d in ("R", "R/profiles/a", "R/profiles/b", "S"):
        (base / d).mkdir(parents=True)
        (base / d / "config.yaml").write_text("")
    (base / "L").symlink_to(base / "R")
    return {"R": base / "R", "a": base / "R/profiles/a", "b": base / "R/profiles/b", "S": base / "S"}


def _lines(home: Path, kind: str) -> list[tuple[str, str]]:
    """(file name, line) of every file of *kind* under `home/logs`: rolled and moved ones included."""
    logs = home / "logs"
    if not logs.is_dir():
        return []
    return [(f.name, line) for f in sorted(logs.iterdir()) if f.name == kind or f.name.startswith(kind + ".")
            for line in f.read_text(encoding="utf-8").splitlines()]


# --- LOG-1: the sink lifecycle -----------------------------------------------------------------


class SinkMachine(RuleBasedStateMachine):
    """Log for homes while they are deleted, tombstoned, recreated, released, rotated by someone
    else, rolled over, closed under the router and restarted."""

    def __init__(self) -> None:
        super().__init__()
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.paths = _tree(self.base)
        # "a~" is a by another spelling (through the link L): one home, one set of files.
        self.homes = {name: Home.at(path) for name, path in self.paths.items()}
        self.homes["a~"] = Home.at(self.base / "L/profiles/a")
        self.files = _files(max_bytes=300, backups=60)
        self.formatter = logging.Formatter(log.FORMAT)
        log.setup(self.homes["R"], self.files, self.formatter)
        self.logger = logging.getLogger("prop.log1")
        self.count = 0
        self.expected: dict[int, tuple[str, tuple[str, ...]]] = {}  # record -> (home, kinds)
        self.deleted: set[str] = set()
        self.tombstoned: set[str] = set()
        self.released: set[str] = set()
        self.moved: dict[Path, set[int]] = {}  # an externally rotated file -> the records it held
        self.rotations = 0  # names each rotated file uniquely: a rename onto an older one would lose it

    def teardown(self) -> None:
        log.shutdown()
        self._tmp.cleanup()

    def _store(self, name: str) -> tuple[ProfileStore, ProfileId]:
        return self.homes[name].store, self.homes[name].profile

    def _forget(self, name: str) -> None:
        self.expected = {k: v for k, v in self.expected.items() if v[0] != name}

    @initialize()
    def open_every_home(self) -> None:
        """Start with every home's files open, so a step acts on a live sink, not only on first opens."""
        for home in ("R", "a", "b", "S"):
            self.log_a_record(home, warning=True)

    @rule(home=st.sampled_from([None, "R", "a", "a~", "b", "S"]), warning=st.booleans())
    def log_a_record(self, home: str | None, warning: bool) -> None:
        self.count += 1
        with bind(self.homes[home]) if home else contextlib.nullcontext():
            self.logger.log(logging.WARNING if warning else logging.INFO, "rec-%d", self.count)
        assert log.flush(30)
        name = "a" if home == "a~" else home
        gone = name in (None, "R") or name in self.released | self.deleted | self.tombstoned
        self.expected[self.count] = ("R" if gone else name, KINDS if warning else KINDS[:1])

    def _live(self) -> list[str]:
        return [n for n in ("a", "b") if n not in self.deleted | self.tombstoned]

    @precondition(lambda self: any(n not in self.deleted for n in ("a", "b")))
    @rule(data=st.data())
    def delete_profile(self, data: st.DataObject) -> None:
        name = data.draw(st.sampled_from([n for n in ("a", "b") if n not in self.deleted]))
        store, profile = self._store(name)
        store.mark(profile, Tomb.INCOMPLETE)
        shutil.rmtree(self.paths[name])
        store.mark(profile, Tomb.DELETED)
        self.deleted.add(name)
        self.tombstoned.discard(name)
        self._forget(name)

    @precondition(lambda self: "S" not in self.deleted)
    @rule()
    def remove_other_root(self) -> None:
        shutil.rmtree(self.paths["S"])
        self.deleted.add("S")
        self._forget("S")

    @precondition(lambda self: self._live())
    @rule(data=st.data())
    def interrupt_a_delete(self, data: st.DataObject) -> None:
        name = data.draw(st.sampled_from(self._live()))
        store, profile = self._store(name)
        store.mark(profile, Tomb.INCOMPLETE)
        self.tombstoned.add(name)

    @precondition(lambda self: self.tombstoned)
    @rule(data=st.data())
    def abandon_a_delete(self, data: st.DataObject) -> None:
        name = data.draw(st.sampled_from(sorted(self.tombstoned)))
        store, profile = self._store(name)
        store.mark(profile, Tomb.NONE)
        self.tombstoned.discard(name)

    @precondition(lambda self: self.deleted)
    @rule(data=st.data())
    def recreate(self, data: st.DataObject) -> None:
        name = data.draw(st.sampled_from(sorted(self.deleted)))
        if name != "S":
            store, profile = self._store(name)
            store.mark(profile, Tomb.NONE)
        self.paths[name].mkdir()
        (self.paths[name] / "config.yaml").write_text("")
        self.deleted.discard(name)

    @rule(name=st.sampled_from(["R", "a", "b", "S"]))
    def remove_logs_dir(self, name: str) -> None:
        shutil.rmtree(self.paths[name] / "logs", ignore_errors=True)
        self.moved = {p: ids for p, ids in self.moved.items() if p.exists()}
        self._forget(name)

    @rule(name=st.sampled_from(["R", "a", "b", "S"]), kind=st.sampled_from(KINDS), recreate=st.booleans())
    def rotate_externally(self, name: str, kind: str, recreate: bool) -> None:
        current = self.paths[name] / "logs" / kind
        if not current.exists():
            return
        self.rotations += 1
        moved = current.with_name(f"{kind}.moved-{self.rotations}")
        current.rename(moved)
        self.moved[moved] = set(map(int, ID.findall(moved.read_text())))
        if recreate:  # logrotate's `create`: a fresh file at the path before the next write
            current.write_text("")

    @rule(name=st.sampled_from(["R", "a", "a~", "b", "S"]))
    def release(self, name: str) -> None:
        log.release(self.homes[name])
        if name != "R":  # the process home is the fallback: released, it reopens on the next record
            self.released.add("a" if name == "a~" else name)

    @rule(name=st.sampled_from(["a", "b", "S"]), through_setup=st.booleans())
    def serve_again(self, name: str, through_setup: bool) -> None:
        if through_setup:
            log.setup(self.homes[name], self.files, self.formatter)
        else:
            assert log.serve([self.homes[name]])
        self.released.discard(name)

    @rule()
    def close_files_underneath(self) -> None:
        """What logging.shutdown() or uvicorn's dictConfig does to every registered handler."""
        for ref in list(logging._handlerList):  # ty: ignore[missing-attribute] -- the private registry those callers walk
            handler = ref()
            if isinstance(handler, logging.FileHandler) and handler.baseFilename.startswith(str(self.base)):
                handler.close()

    @rule()
    def restart(self) -> None:
        log.shutdown()
        log.setup(self.homes["R"], self.files, self.formatter)
        self.released.clear()

    @invariant()
    def each_record_is_written_once_where_it_belongs(self) -> None:
        found: dict[tuple[int, str], list[str]] = {}
        for name in ("R", "a", "b", "S"):
            for kind in KINDS:
                for _, line in _lines(self.paths[name], kind):
                    for rid in ID.findall(line):
                        found.setdefault((int(rid), kind), []).append(name)
        want = {(rid, kind): [home] for rid, (home, kinds) in self.expected.items() for kind in kinds}
        assert found == want

    @invariant()
    def a_deleted_home_stays_deleted(self) -> None:
        for name in self.deleted:
            assert not self.paths[name].exists(), name

    @invariant()
    def a_file_rotated_away_takes_no_more_records(self) -> None:
        for path, ids in self.moved.items():
            if path.exists():
                assert set(map(int, ID.findall(path.read_text()))) == ids


SinkMachine.TestCase.settings = settings(max_examples=120, stateful_step_count=40, deadline=None,
                                         suppress_health_check=[HealthCheck.too_slow])
test_each_record_is_written_once_and_no_deleted_home_comes_back = SinkMachine.TestCase


def _ids(home: Path, kind: str) -> list[int]:
    return [int(rid) for _, line in _lines(home, kind) for rid in ID.findall(line)]


@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.integers(1, 6), st.integers(1, 6), st.sampled_from(["incomplete", "deleted"]))
def test_a_delete_that_begins_while_a_homes_files_are_open_sends_its_later_records_home(
        before: int, after: int, how: str) -> None:
    """The machine's slow path, fixed: a's files are open when its delete begins, and every record
    bound to a afterwards goes to the process home's files, none into a's (LOG-1)."""
    logger = logging.getLogger("prop.log1.open")
    with _logging(logging.Formatter(log.FORMAT)) as paths:
        a = Home.at(paths["a"])
        for n in range(before):
            with bind(a):
                logger.info("rec-%d", n)
        assert log.flush(30) and log.is_set_up(a)
        a.store.mark(a.profile, Tomb.INCOMPLETE)
        if how == "deleted":
            shutil.rmtree(paths["a"])
            a.store.mark(a.profile, Tomb.DELETED)
        for n in range(before, before + after):
            with bind(a):
                logger.info("rec-%d", n)
        assert log.flush(30)
        assert _ids(paths["R"], "agent.log") == list(range(before, before + after))
        if how == "incomplete":
            assert _ids(paths["a"], "agent.log") == list(range(before))
        else:
            assert not paths["a"].exists()


@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.sampled_from(["R", "a"]), st.integers(1, 5), st.integers(1, 5), st.booleans())
def test_a_file_rotated_away_by_another_tool_takes_no_more_records(name: str, before: int, after: int,
                                                                   recreate: bool) -> None:
    """logrotate (`create` or not) or `mv` moves agent.log away: later records go to a file at the
    path again, never into the moved one."""
    logger = logging.getLogger("prop.log1.rotate")
    with _logging(logging.Formatter(log.FORMAT)) as paths:
        home = Home.at(paths[name])
        with contextlib.nullcontext() if name == "R" else bind(home):
            for n in range(before):
                logger.info("rec-%d", n)
        assert log.flush(30)
        current = paths[name] / "logs" / "agent.log"
        current.rename(current.with_name("agent.log.rotated"))
        if recreate:
            current.write_text("")
        with contextlib.nullcontext() if name == "R" else bind(home):
            for n in range(before, before + after):
                logger.info("rec-%d", n)
        assert log.flush(30)
        moved = [int(rid) for rid in ID.findall(current.with_name("agent.log.rotated").read_text())]
        assert moved == list(range(before))
        assert [int(rid) for rid in ID.findall(current.read_text())] == list(range(before, before + after))


# --- redaction: the formatter runs on every line, with the record's home bound ---------------


SECRET = re.compile(r"SECRET-\w+")


class ToyRedactor(logging.Formatter):
    """Masks `SECRET-*` with the home bound while it formats, as a per-profile policy reads it."""

    def format(self, record: logging.LogRecord) -> str:
        home = bound()
        return SECRET.sub(f"<{home.path.name if home else 'process'}>", super().format(record))


@contextlib.contextmanager
def _logging(formatter: logging.Formatter, max_bytes: int = 5 * log.MB) -> Generator[dict[str, Path]]:
    with tempfile.TemporaryDirectory() as tmp:
        paths = _tree(Path(tmp))
        log.setup(Home.at(paths["R"]), _files(max_bytes, 200), formatter)
        try:
            yield paths
        finally:
            log.shutdown()


events = st.lists(st.tuples(st.sampled_from([None, "R", "a", "b", "S", "gone"]),
                            st.sampled_from(["message", "argument", "exception"]),
                            st.booleans(), st.text(string.ascii_letters + string.digits, min_size=1, max_size=12)),
                  min_size=1, max_size=25)


@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(events)
def test_every_line_written_is_redacted_under_its_own_home(batch: list[tuple[str | None, str, bool, str]]) -> None:
    logger = logging.getLogger("prop.redact")
    with _logging(ToyRedactor(log.FORMAT), max_bytes=400) as paths:
        (paths["R"] / "profiles/gone").mkdir()  # a delete that finished: tombstone, no directory
        Home.at(paths["R"]).store.mark(ProfileId("gone"), Tomb.DELETED)
        homes = {name: Home.at(path) for name, path in paths.items()}
        homes["gone"] = Home.at(paths["R"] / "profiles/gone")
        shutil.rmtree(paths["R"] / "profiles/gone")
        for target, where, warning, word in batch:
            level, secret = logging.WARNING if warning else logging.INFO, "SECRET-" + word
            with bind(homes[target]) if target else contextlib.nullcontext():
                if where == "message":
                    logger.log(level, f"token {secret} seen")
                elif where == "argument":
                    logger.log(level, "token %s seen", secret)
                else:
                    try:
                        raise ValueError("bad token " + secret)  # the traceback quotes this line
                    except ValueError:
                        logger.log(level, "failed", exc_info=True)
        assert log.flush(30)
        written = 0
        for name in ("R", "a", "b", "S"):
            mask = "<process>" if name == "R" else f"<{name}>"
            for kind in KINDS:
                for _, line in _lines(paths[name], kind):
                    written += 1
                    assert "SECRET-" not in line, line
                    assert all(m == mask for m in re.findall(r"<\w+>", line)), (name, line)
        assert written >= len(batch)
        assert not (paths["R"] / "profiles/gone").exists()


# --- session tags: the emitting thread's, whatever thread writes ------------------------------


session_ids = st.one_of(st.none(), st.text(string.ascii_lowercase + string.digits + "-", min_size=1, max_size=10))
LINE = re.compile(r"^\S+ \S+ INFO(?: \[([^\]]*)\])? prop\.tags: thread-(\d+) ")


@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.lists(st.tuples(session_ids, st.sampled_from([None, "a", "b"])), min_size=2, max_size=6),
       st.integers(1, 15))
def test_a_lines_session_tag_is_the_emitting_threads(threads: list[tuple[str | None, str | None]],
                                                      per_thread: int) -> None:
    logger = logging.getLogger("prop.tags")
    with _logging(logging.Formatter(log.FORMAT)) as paths:
        homes = {name: Home.at(paths[name]) for name in ("a", "b")}
        start = threading.Barrier(len(threads))

        def work(index: int, session: str | None, target: str | None) -> None:
            if session is None:
                log.clear_session_context()
            else:
                log.set_session_context(session)
            start.wait()  # every thread has set its id before any logs
            with bind(homes[target]) if target else contextlib.nullcontext():
                for k in range(per_thread):
                    logger.info("thread-%d line-%d", index, k)

        workers = [threading.Thread(target=work, args=(i, s, t)) for i, (s, t) in enumerate(threads)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join()
        assert log.flush(30)
        seen: dict[int, int] = {}
        for name in ("R", "a", "b"):
            for _, line in _lines(paths[name], "agent.log"):
                match = LINE.match(line)
                assert match, line
                index = int(match[2])
                assert match[1] == threads[index][0], line
                assert name == (threads[index][1] or "R"), line
                seen[index] = seen.get(index, 0) + 1
        assert seen == dict.fromkeys(range(len(threads)), per_thread)
