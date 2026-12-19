"""A rollback's commit and file come from the model or the user; no spelling of them reaches outside the project.

`/rollback <hash> [file]`, `checkpoints diff` and the agent's own restore pass both strings to git. `main`
255f59de18 closed two holes: a "hash" that is a git option (`--output=<path>` writes a file anywhere) and a
file path that climbs out of the working directory (`../../.bashrc` checked out over the user's own file).
For any hostile commit or file spelling, the restore and the diff refuse with a plain reason, and nothing in or
beside the project changes; a real snapshot and a file inside the project still restore.
"""

import hashlib
import os
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from hermes.agent.checkpoints import CheckpointError, CheckpointStore

_OPTION = st.sampled_from(("--output=", "--patch", "-p", "--exec=touch ", "--upload-pack=", "-o", "--help", "-"))
_HOSTILE_COMMIT = st.one_of(
    st.builds(lambda flag, tail: flag + tail, _OPTION, st.sampled_from(("", "../escaped", "/tmp/x", "HEAD"))),
    st.text(st.sampled_from("0123456789abcdefg xyz-_./:~^@{}"), min_size=1, max_size=70).filter(
        lambda t: not all(c in "0123456789abcdef" for c in t) or not 4 <= len(t) <= 64),
    st.sampled_from(("", "   ", "HEAD", "HEAD~1", "master", "abc", "a" * 65, "0123456789abcdefg")),
)
_HOSTILE_FILE = st.one_of(
    st.builds(lambda ups, name: "../" * ups + name, st.integers(1, 4), st.sampled_from(("outside.txt", ".bashrc"))),
    st.builds(lambda name: f"sub/../../{name}", st.sampled_from(("outside.txt", "x"))),
    st.sampled_from(("/etc/passwd", "", "   ", "{outside}")),
)


def _tree(root: Path) -> dict[str, str]:
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file() and "checkpoints" not in p.parts}


@pytest.fixture(scope="module")
def project(tmp_path_factory: pytest.TempPathFactory) -> tuple[CheckpointStore, Path, str]:
    root = tmp_path_factory.mktemp("rollback")
    work = root / "project"
    (work / "sub").mkdir(parents=True)
    (work / "notes.md").write_text("first draft\n")
    (work / "sub" / "deep.txt").write_text("deep\n")
    (root / "outside.txt").write_text("the user's own file\n")
    store = CheckpointStore(root / "checkpoints", {"PATH": os.environ["PATH"], "HOME": "/nonexistent"})
    assert store.take(work, "before edit")
    (work / "notes.md").write_text("second draft\n")
    assert store.take(work, "before second edit")
    commit = store.checkpoints(work)[-1].hash
    return store, work, commit


@given(commit=_HOSTILE_COMMIT)
@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
def test_a_hostile_commit_is_refused_and_changes_nothing(project, commit: str) -> None:
    store, work, _ = project
    before = _tree(work.parent)
    for action in (lambda: store.restore(work, commit), lambda: store.diff(work, commit),
                   lambda: store.restore(work, commit, file="notes.md")):
        with pytest.raises(CheckpointError) as refused:
            action()
        assert any(word in str(refused.value) for word in ("Empty commit", "Invalid commit hash", "not found"))
    assert _tree(work.parent) == before
    assert not any(p.name in ("escaped", "x") for p in work.parent.rglob("*"))


@given(file=_HOSTILE_FILE)
@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
def test_a_file_outside_the_project_is_never_restored_over(project, file: str) -> None:
    store, work, commit = project
    file = file.replace("{outside}", str(work.parent / "outside.txt"))
    before = _tree(work.parent)
    with pytest.raises(CheckpointError) as refused:
        store.restore(work, commit, file=file)
    assert any(word in str(refused.value) for word in ("Empty file path", "must be relative", "escapes"))
    assert _tree(work.parent) == before
    assert (work.parent / "outside.txt").read_text() == "the user's own file\n"


def test_a_real_snapshot_and_a_file_inside_still_restore(project) -> None:
    store, work, commit = project
    (work / "sub" / "deep.txt").write_text("changed\n")
    store.restore(work, commit, file="sub/../sub/deep.txt")
    assert (work / "sub" / "deep.txt").read_text() == "deep\n"
    store.restore(work, commit[:12])
    assert (work / "notes.md").read_text() == "first draft\n"
