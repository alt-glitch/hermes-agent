"""MF1: the file-mutation verifier names exactly the edits that failed for good. Over any sequence of
`write_file`/`patch` results on a few files (failed, landed, a V4A patch over two files) and edits made
behind the tools' back (a terminal command): a file whose newest edit failed, untouched on disk since,
is named once in the footer; a file whose newest edit landed, or that changed on disk after its
first failure since the last landed edit, is not; the header counts the entries."""
from __future__ import annotations

import json
import re
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from hermes.agent.mutation_check import MutationLedger
from hermes.tools import Status

FILES = ("a.txt", "b.txt", "sub/c.txt")
FAILED = json.dumps({"success": False, "error": "Could not find a match for old_string in the file"})

op = st.one_of(
    st.tuples(st.just("fail_write"), st.sampled_from(FILES)),
    st.tuples(st.just("fail_patch"), st.sampled_from(FILES)),
    st.tuples(st.just("land_write"), st.sampled_from(FILES)),
    st.tuples(st.just("land_patch"), st.sampled_from(FILES)),
    st.tuples(st.just("fail_v4a"), st.tuples(st.sampled_from(FILES), st.sampled_from(FILES))),
    st.tuples(st.just("touch"), st.sampled_from(FILES)),
)


def apply(ledger: MutationLedger, work: Path, kind: str, target: object, tick: int) -> None:
    if kind == "touch":
        path = work / str(target)
        path.write_text("x" * (100 + tick))  # a size no other write gives: mtimes can be coarser than a test
        return
    if kind == "fail_v4a":
        assert isinstance(target, tuple)
        first, second = target
        hunk = "\n@@\n-a\n+b\n"
        body = f"*** Begin Patch\n*** Update File: {first}{hunk}*** Update File: {second}{hunk}*** End Patch"
        ledger.record("patch", json.dumps({"patch": body}), Status.OK, FAILED)
        return
    path = str(target)
    if kind == "fail_write":
        ledger.record("write_file", json.dumps({"path": path, "content": "y"}), Status.OK,
                      json.dumps({"error": f"Refusing to overwrite {path}: stale"}))
    elif kind == "fail_patch":
        ledger.record("patch", json.dumps({"path": path, "old_string": "q", "new_string": "r"}), Status.OK, FAILED)
    elif kind == "land_write":
        (work / path).write_text(f"written {tick}")
        ledger.record("write_file", json.dumps({"path": path, "content": "y"}), Status.OK,
                      json.dumps({"bytes_written": 1, "resolved_path": str(work / path)}))
    else:
        (work / path).write_text(f"patched {tick}")
        ledger.record("patch", json.dumps({"path": path, "old_string": "q", "new_string": "r"}), Status.OK,
                      json.dumps({"success": True, "files_modified": [str(work / path)]}))


@settings(max_examples=300, deadline=None)
@given(ops=st.lists(op, max_size=14))
def test_mf1_the_footer_names_exactly_the_edits_that_failed_for_good(tmp_path_factory, ops) -> None:
    work = tmp_path_factory.mktemp("w")
    (work / "sub").mkdir()
    for name in FILES:
        (work / name).write_text("seed")
    ledger = MutationLedger(work)
    newest: dict[str, str] = {}          # file -> "failed" | "landed" | "touched-after-failure"
    for tick, (kind, target) in enumerate(ops):
        apply(ledger, work, kind, target, tick)
        names = [str(t) for t in target] if isinstance(target, tuple) else [str(target)]
        for name in names:
            if kind.startswith("fail"):
                # The first failure is kept with the file's state at that moment (as `main`): a file
                # changed after it stays unnamed even when it fails again before anything lands.
                state = newest.get(name)
                newest[name] = state if state in ("failed", "touched") else "failed"
            elif kind.startswith("land"):
                newest[name] = "landed"
            elif newest.get(name) == "failed":
                newest[name] = "touched"
    footer = ledger.footer()
    named = re.findall(r"^  • `([^`]+)` — ", footer, re.MULTILINE)
    expected = sorted(name for name, state in newest.items() if state == "failed")
    assert sorted(named) == expected
    assert len(named) == len(set(named))
    if named:
        assert footer.startswith(f"⚠️ File-mutation verifier: {len(named)} file edit(s) FAILED")
    else:
        assert footer == ""
