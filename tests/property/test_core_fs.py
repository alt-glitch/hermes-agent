"""Shared state files (PM-11, C07/C18, TS04/T18, PP-13): a read never guesses, a write is all or
nothing, and a read-modify-write never drops another writer's change."""

import json
import os
import signal
import stat
import subprocess
import sys
import tempfile
import textwrap
import time
from pathlib import Path

import pytest
from hypothesis import HealthCheck, assume, example, given, settings
from hypothesis import strategies as st

from hermes.core import fs

_BOMS = [(b"\xef\xbb\xbf", "utf-8"), (b"\xff\xfe\x00\x00", "utf-32-le"), (b"\x00\x00\xfe\xff", "utf-32-be"),
         (b"\xff\xfe", "utf-16-le"), (b"\xfe\xff", "utf-16-be")]
FS = settings(max_examples=100, deadline=None, suppress_health_check=[HealthCheck.too_slow])
json_values = st.recursive(
    st.none() | st.booleans() | st.integers() | st.text(max_size=20),
    lambda inner: st.lists(inner, max_size=4) | st.dictionaries(st.text(max_size=8), inner, max_size=4),
    max_leaves=12,
)


# --- PM-11: every byte string decodes to a value, MISSING or Corrupt --------------------------

def _mutations(value: object) -> st.SearchStrategy[bytes]:
    text = json.dumps(value)
    return st.sampled_from([
        text.encode(),
        b"\xef\xbb\xbf" + text.encode(),            # Notepad's BOM
        text.replace(",", ",\r\n").encode(),        # CRLF
        text.encode("utf-16"),                      # UTF-16 with BOM
        text.encode()[: max(0, len(text) // 2)],    # torn
        b"",                                        # zero bytes
        text.encode() + b"\xff",                    # invalid UTF-8 tail
    ])


@FS
@given(st.one_of(st.binary(max_size=64), json_values.flatmap(_mutations)))
@example(b"\xef\xbb\xbf{}")   # the selected.json that crashed prepare_runtime
@example(b"")
def test_read_json_maps_every_byte_string_to_a_defined_outcome(raw: bytes) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp, "state.json")
        path.write_bytes(raw)
        value = fs.read_json(path)
        codec = next((c for b, c in _BOMS if raw.startswith(b)), None)
        body = raw[len(next(b for b, c in _BOMS if c == codec)):] if codec else raw
        try:
            expected = json.loads(body.decode(codec or "utf-8"))
        except (ValueError, RecursionError):
            assert isinstance(value, fs.Corrupt) and value.raw == raw
        else:
            assert value == expected
        # Every reader of one file agrees on valid versus fallback.
        state = fs.read_state(path, lambda v: v)
        assert isinstance(state, fs.Corrupt) == isinstance(value, fs.Corrupt)
        assert fs.read_json(Path(tmp, "absent.json")) is fs.MISSING


@FS
@given(st.text(max_size=40), st.sampled_from([b"", b"\xef\xbb\xbf", b"\xff\xfe"]), st.booleans())
def test_text_means_the_same_with_any_bom_or_line_ending(text: str, bom: bytes, crlf: bool) -> None:
    plain = text.replace("\r\n", "\n").replace("\r", "\n")
    # FF FE 00 00 is the UTF-32-LE mark, so UTF-16 text that starts with NUL is those same bytes:
    # no reader can tell the two apart, and the decoder takes the longer mark.
    assume(not (bom == b"\xff\xfe" and plain.startswith("\x00")))
    body = plain.replace("\n", "\r\n") if crlf else plain
    raw = bom + body.encode("utf-16-le" if bom == b"\xff\xfe" else "utf-8", "surrogatepass")
    assert fs.decode_text(raw) == plain


# --- C07/C18: a crash at any byte leaves the old value or the new one -------------------------

_WRITER = textwrap.dedent("""
    import json, resource, signal, sys
    from hermes.core import fs
    path, limit, payload = sys.argv[1], int(sys.argv[2]), sys.argv[3]
    signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
    resource.setrlimit(resource.RLIMIT_FSIZE, (limit, resource.RLIM_INFINITY))
    fs.write_json(path, json.loads(payload))
""")


def _crash_write(path: Path, limit: int, payload: object) -> None:
    subprocess.run([sys.executable, "-c", _WRITER, str(path), str(limit), json.dumps(payload)],
                   capture_output=True, check=False, timeout=30)


@pytest.mark.platforms("linux", "macos")
@settings(max_examples=40, deadline=None)
@given(old=json_values, new=json_values, cut=st.floats(0, 1))
@example(old={"fingerprint": "abc", "failed_attempts": 2}, new={"fingerprint": "abc", "failed_attempts": 3}, cut=0.2)
def test_a_write_cut_short_by_a_full_disk_leaves_old_or_new(old: object, new: object, cut: float) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp, "ledger.json")
        fs.write_json(path, old)
        size = len((json.dumps(new, indent=2, ensure_ascii=False) + "\n").encode())
        _crash_write(path, int(size * cut), new)
        assert fs.read_json(path) in (old, new)
        assert [p.name for p in Path(tmp).iterdir()] == ["ledger.json"]  # no temp litter


# --- TS04/T18: concurrent read-modify-write keeps every writer's entry ------------------------

_BUMPER = textwrap.dedent("""
    import sys
    from hermes.core import fs
    path, writer, count = sys.argv[1], sys.argv[2], int(sys.argv[3])
    for i in range(count):
        def change(store):
            store[f"{writer}-{i}"] = i
            store["counter"] = store.get("counter", 0) + 1
        fs.update_json(path, change, default=dict)
""")


@pytest.mark.platforms("linux", "macos")
@settings(max_examples=8, deadline=None)
@given(writers=st.integers(2, 4), count=st.integers(1, 15))
def test_concurrent_writers_never_drop_each_others_entries(writers: int, count: int) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "allowlist.json")
        fs.write_json(path, {"operator": "kept"})
        procs = [subprocess.Popen([sys.executable, "-c", _BUMPER, path, f"w{n}", str(count)]) for n in range(writers)]
        assert [proc.wait(60) for proc in procs] == [0] * writers
        store = fs.read_json(path)
        assert store["counter"] == writers * count
        assert store["operator"] == "kept"
        assert all(f"w{n}-{i}" in store for n in range(writers) for i in range(count))


@given(st.binary(max_size=16))
@settings(max_examples=50, deadline=None)
def test_a_writer_refuses_to_replace_a_file_it_cannot_read(raw: bytes) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp, "lock.json")
        path.write_bytes(raw)
        if isinstance(fs.read_json(path), fs.Corrupt):
            with pytest.raises(fs.CorruptFile):
                fs.update_json(path, lambda store: store.update(x=1), default=dict)
            assert path.read_bytes() == raw


# --- PP-13: a secret is owner-only from its first byte, and no mode lands through a link -----

@pytest.mark.platforms("linux", "macos")
@settings(max_examples=50, deadline=None)
@given(umask=st.sampled_from([0o000, 0o002, 0o022, 0o077]), linked=st.booleans(), existed=st.booleans(),
       old_mode=st.sampled_from([0o644, 0o600, 0o666]))
def test_secrets_are_owner_only_and_never_chmod_a_foreign_inode(umask: int, linked: bool, existed: bool,
                                                                 old_mode: int) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        home, outside = Path(tmp, "home"), Path(tmp, "outside")
        home.mkdir()
        outside.mkdir(mode=0o755)
        outside.chmod(0o755)
        target = outside / ".env" if linked else home / ".env"
        if existed:
            target.write_text("OLD=1\n")
            target.chmod(old_mode)
            (outside / "hardlink").hardlink_to(target)
        if linked:
            (home / ".env").symlink_to(target)
        previous = os.umask(umask)
        try:
            fs.write_secret(home / ".env", "TOKEN=secret\n")
        finally:
            os.umask(previous)
        assert stat.S_IMODE(os.stat(target).st_mode) == 0o600
        assert (home / ".env").read_text() == "TOKEN=secret\n"
        assert (home / ".env").is_symlink() == linked
        assert stat.S_IMODE(outside.stat().st_mode) == 0o755
        if existed:  # the old inode was replaced, never chmodded
            assert stat.S_IMODE((outside / "hardlink").stat().st_mode) == old_mode


# --- the kernel releases a dead holder's lock --------------------------------------------------

_HOLDER = textwrap.dedent("""
    import sys, time
    from hermes.core import fs
    lock = fs.FileLock(sys.argv[1])
    lock.acquire()
    print("held", flush=True)
    time.sleep(60)
""")


@pytest.mark.platforms("linux", "macos")
def test_a_killed_holders_lock_is_free_at_once_and_a_live_one_is_not() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        lock_path = os.path.join(tmp, "auth.lock")
        holder = subprocess.Popen([sys.executable, "-c", _HOLDER, lock_path], stdout=subprocess.PIPE, text=True)
        try:
            assert holder.stdout is not None and holder.stdout.readline() == "held\n"
            with pytest.raises(fs.LockTimeout):
                fs.FileLock(lock_path, timeout=0.2).acquire()
            holder.send_signal(signal.SIGKILL)
            holder.wait(10)
            started = time.monotonic()
            with fs.FileLock(lock_path, timeout=5):
                assert time.monotonic() - started < 1
        finally:
            holder.kill()
            holder.wait()


def test_a_lock_is_reentrant_in_its_thread() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        lock = fs.FileLock(os.path.join(tmp, "x.lock"), timeout=1)
        with lock, lock:
            pass
        with lock:
            pass



# --- the atomic writer at the edges main fixed (9a4c2892b6, 714013c493) ------------------------


def _link_into(tmp: Path, target_dir: Path) -> tuple[Path, Path]:
    target = target_dir / "config.yaml"
    target.write_text("old: 1\n", encoding="utf-8")
    links = tmp / "links"
    links.mkdir()
    link = links / "config.yaml"
    link.symlink_to(target)
    return link, target


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="POSIX permissions; root writes anywhere")
def test_a_write_through_a_symlink_stages_beside_the_real_file(tmp_path):
    """A dotfiles setup: the home's `config.yaml` is a link out of a folder the writer may not
    write into. The temp file is staged beside the link's target, so the write lands, the link
    stays a link, and nothing is left in either folder (main 9a4c2892b6)."""
    real = tmp_path / "dotfiles"
    real.mkdir()
    link, target = _link_into(tmp_path, real)
    link.parent.chmod(0o555)
    try:
        fs.atomic_write(link, "new: 2\n")
    finally:
        link.parent.chmod(0o755)
    assert link.is_symlink() and target.read_text(encoding="utf-8") == "new: 2\n"
    assert sorted(p.name for p in real.iterdir()) == ["config.yaml"]


def test_a_write_through_a_symlink_to_another_disk_is_atomic(tmp_path):
    """The link's target on another file system (`/dev/shm` here): a temp file beside the link
    could only be renamed across devices, which fails (EXDEV); staged beside the target it is
    one rename on the target's own disk."""
    shm = Path("/dev/shm")
    if not shm.is_dir() or os.stat(shm).st_dev == os.stat(tmp_path).st_dev:
        pytest.skip("no second file system to link into")
    other = Path(tempfile.mkdtemp(dir=shm, prefix="hermes-fs-"))
    try:
        link, target = _link_into(tmp_path, other)
        fs.atomic_write(link, "new: 2\n")
        assert link.is_symlink() and target.read_text(encoding="utf-8") == "new: 2\n"
        assert sorted(p.name for p in other.iterdir()) == ["config.yaml"]
    finally:
        for p in other.iterdir():
            p.unlink()
        other.rmdir()


@pytest.mark.skipif(os.name == "nt", reason="POSIX modes")
@pytest.mark.parametrize(("umask", "mode"), [(0o022, 0o644), (0o027, 0o640), (0o077, 0o600)])
def test_a_new_file_follows_the_umask_and_a_secret_stays_owner_only(tmp_path, umask, mode):
    """A new non-secret file gets the mode the process umask gives any new file, not mkstemp's
    0600 (main 714013c493: shared homes and Docker volumes lost group read); a secret is 0600
    under any umask; an existing file keeps its mode. Run in a child: the umask is the process's."""
    script = textwrap.dedent(f"""
        import os, sys
        from hermes.core import fs
        os.umask({umask:#o})
        root = sys.argv[1]
        fs.atomic_write(os.path.join(root, "plain"), "x")
        fs.write_secret(os.path.join(root, "secret"), "x")
        kept = os.path.join(root, "kept")
        open(kept, "w").close()
        os.chmod(kept, 0o604)
        fs.atomic_write(kept, "y")
    """)
    subprocess.run([sys.executable, "-c", script, str(tmp_path)], check=True, timeout=60)
    modes = {p.name: stat.S_IMODE(p.stat().st_mode) for p in tmp_path.iterdir()}
    assert modes == {"plain": mode, "secret": 0o600, "kept": 0o604}


@given(st.dictionaries(st.text(max_size=6), st.text(st.characters(codec=None, categories=["Cs", "L", "N"]),
                                                     max_size=8), max_size=4))
@example({"cwd": "a\udcffb", "plain": "café"})
@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
def test_a_lone_surrogate_round_trips_through_write_json(tmp_path, value):
    """`os.fsdecode` of a non-UTF-8 cwd or argv gives a lone surrogate; the JSON writer stores it
    escaped and the reader gives back the same string (main 4157494d2f: the write raised
    UnicodeEncodeError, which callers guarding OSError never saw, and the file was not written)."""
    path = Path(tempfile.mkdtemp(dir=tmp_path)) / "crumb.json"
    fs.write_json(path, value)
    assert fs.read_json(path) == value
    assert [p.name for p in path.parent.iterdir()] == ["crumb.json"]
