"""PM-11: every pm state file maps any byte string to the parsed value, `Missing` or `Corrupt`,
and every reader of one file agrees.

Readers: the store record, the install state, a family's selection, a generation manifest, a lease
record, the latest receipt, the lock. Generated input: raw bytes and structured mutations of valid
documents (BOM, CRLF, torn, UTF-16, wrong JSON types). No exception escapes a reader other than the
one each documents (`InstallError` for an unreadable store or install record, which refuses rather
than guessing "empty"), and the two readers of a family's selection (`selection()` for boot and
`collect`) agree on whether it is usable.
"""

from __future__ import annotations

import contextlib
import json
import tempfile
from pathlib import Path

from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from pm import InstallError
from pm.disk.fs import Corrupt, Missing, read_state
from pm.environments.generation import Family, Selection
from pm.disk.lease import read_record
from pm.artifacts.lockfile import Lock, LockError
from pm.disk.receipt import latest
from pm.environments.state import InstallState, StateDir
from pm.disk.store import Store, StoreState

FILES = settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.too_slow])
json_values = st.recursive(
    st.none() | st.booleans() | st.integers() | st.text(max_size=12),
    lambda inner: st.lists(inner, max_size=4) | st.dictionaries(st.text(max_size=10), inner, max_size=4),
    max_leaves=10,
)
VALID = [
    {"schema": 2, "entries": {"node-1-linux-x64": {"package": "node", "version": "1", "target": "linux-x64",
                                                   "artifacts": ["a" * 64], "digest": "b" * 64, "users": []}}},
    {"schema": 2, "checkout": "/x", "tools": {"node": "node-1"}, "declined": [], "extras": {"added": ["voice"]}},
    {"generation": "20261210-abcd", "token": 3, "retired": {"20261209-ffff": 1.5}},
    {"schema": 1, "kind": "sync", "outcome": "ok"},
]


def _mutations(value: object) -> st.SearchStrategy[bytes]:
    text = json.dumps(value)
    return st.sampled_from([text.encode(), b"\xef\xbb\xbf" + text.encode(), text.replace(",", ",\r\n").encode(),
                            text.encode("utf-16"), text.encode()[: len(text) // 2], b"", text.encode() + b"\xff"])


documents = st.one_of(st.binary(max_size=80), json_values.flatmap(_mutations),
                      st.sampled_from(VALID).flatmap(_mutations))


@FILES
@given(documents)
@example(b"\xef\xbb\xbf" + json.dumps(VALID[2]).encode())  # main: a BOM'd selected.json crashed prepare_runtime
@example(b"")  # main: a zero-byte selected.json raised in every reader
def test_every_reader_maps_any_bytes_to_a_value_missing_or_corrupt(raw: bytes) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for name in ("store.json", "state.json", "selected.json", "latest.json", "lock.json", "manifest.json", ".lock"):
            (root / name).write_bytes(raw)
        try:
            Store(root).read()
        except InstallError:
            assert isinstance(read_state(root / "store.json", StoreState.parse), Corrupt)
        try:
            StateDir(root, root).read()
        except InstallError:
            assert isinstance(read_state(root / "state.json", InstallState.parse), Corrupt)
        family = Family(root)
        boot_view = family.selection()
        collect_view = read_state(root / "selected.json", Selection.parse)
        assert isinstance(boot_view, Selection)
        assert (boot_view.generation is not None) == (isinstance(collect_view, Selection) and
                                                       collect_view.generation is not None)
        assert family.collect(timeout=1).busy == isinstance(collect_view, Corrupt)
        latest(root)
        read_record(root / ".lock")
        with contextlib.suppress(LockError):
            Lock.load(root / "lock.json")


@FILES
@given(st.sampled_from(VALID[:3]))
def test_a_bom_never_changes_what_a_valid_file_means(value: dict) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        plain, bommed = Path(tmp) / "a", Path(tmp) / "b"
        plain.write_bytes(json.dumps(value).encode())
        bommed.write_bytes(b"\xef\xbb\xbf" + json.dumps(value).encode())
        for parse in (StoreState.parse, InstallState.parse, Selection.parse):
            a, b = read_state(plain, parse), read_state(bommed, parse)
            assert type(a) is type(b)
            if not isinstance(a, (Corrupt, Missing)):
                assert a == b
