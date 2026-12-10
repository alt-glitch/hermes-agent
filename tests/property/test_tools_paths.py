"""TS17 / PP-07: path identity and containment follow the file the OS opens, not the spelling.

Over a real temp tree with a directory symlink, a file symlink, a hard link, a sibling whose name
extends another's, ``..`` through a symlink, ``./``, ``//`` and trailing ``/``:

* ``is_within(p, r)`` holds iff ``realpath(p)`` is ``realpath(r)`` or one of its descendants (``/`` included);
* two spellings get one V4A overlay key iff they name the same directory entry, and a V4A patch
  that edits one file twice through two spellings validates the second edit against the first.

PP-11: a file-tool path's ``~`` names the task's one home (here the profile home) whatever the
separator on a Windows path, and stays a literal name elsewhere.
"""

import os
import tempfile
from pathlib import Path

import pytest
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from terminal_backends.workspace_paths import _expand_tilde
from hermes_core.paths import is_within
from utils.path_safety import respell_home_prefix, validate_within_dir

_SETTINGS = settings(max_examples=400, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])


@pytest.fixture(scope="module")
def tree(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("tree").resolve()
    (root / "real" / "sub").mkdir(parents=True)
    (root / "real2").mkdir()
    for name in ("real/f.txt", "real/g.txt", "real/sub/h.txt", "real2/f.txt"):
        (root / name).write_text(f"{name}\n")
    (root / "lnk").symlink_to(root / "real", target_is_directory=True)
    (root / "flink").symlink_to(root / "real" / "f.txt")
    os.link(root / "real" / "g.txt", root / "hard.txt")
    return root


_TARGETS = ["real/f.txt", "real/g.txt", "real/sub/h.txt", "real/new.txt", "real/sub/new2.txt",
            "real2/f.txt", "hard.txt", "flink", "real", "real/sub"]


@st.composite
def _spellings(draw, targets=tuple(_TARGETS), tails=("", "", "/", "/.")):
    """A relative spelling of one of *targets*, rewritten through aliases that open the same entry."""
    parts = draw(st.sampled_from(targets)).split("/")
    if parts[0] == "real" and draw(st.booleans()):
        parts[0] = "lnk"
    if parts[0] in ("real", "lnk") and len(parts) > 1 and draw(st.booleans()):
        parts[1:1] = ["sub", ".."]
    out = [parts[0]]
    for part in parts[1:]:
        out.extend(draw(st.lists(st.sampled_from([".", ""]), max_size=2)))
        out.append(part)
    return "/".join(out) + draw(st.sampled_from(tails))


def _inside_oracle(path: str, root: str) -> bool:
    current, base = os.path.realpath(path), os.path.realpath(root)
    while True:
        if current == base:
            return True
        parent = os.path.dirname(current)
        if parent == current:
            return False
        current = parent


@_SETTINGS
@given(_spellings(), st.sampled_from(["/", "", "real", "lnk", "real2", "real/sub", "lnk/sub/..", "flink"]),
       st.sampled_from(["", "/"]), st.booleans())
@example("real/f.txt", "/", "", True)
@example("real2/f.txt", "real", "", False)
@example("lnk/sub/../f.txt", "real", "/", True)
def test_is_within_matches_real_path_ancestry(tree, spelled, root_rel, root_tail, as_path):
    path = str(tree / spelled)
    root = (root_rel if root_rel == "/" else str(tree / root_rel) if root_rel else str(tree)) + root_tail
    expected = _inside_oracle(path, root)
    args = (Path(path), Path(root)) if as_path else (path, root)
    assert is_within(*args) is expected
    assert (validate_within_dir(Path(path), Path(root)) is None) is expected


def _file_ops(cwd: Path):
    from terminal_backends.local import LocalEnvironment
    from tools.file_operations import ShellFileOperations
    return ShellFileOperations(LocalEnvironment(cwd=str(cwd), timeout=30))


@pytest.fixture(scope="module")
def local_ops(tree):
    return _file_ops(tree)


def _same_entry(tree: Path, p: str, q: str) -> bool:
    def needs_dir(s: str) -> bool:
        return s.rstrip(".").endswith("/")
    return needs_dir(p) == needs_dir(q) and os.path.realpath(tree / p) == os.path.realpath(tree / q)


@_SETTINGS
@given(_spellings(), _spellings())
@example("real/f.txt", "lnk/f.txt")
@example("real/g.txt", "hard.txt")
@example("real/f.txt", "real/f.txt/")
def test_overlay_keys_meet_exactly_when_spellings_open_one_entry(tree, local_ops, p, q):
    keys = local_ops.overlay_keys({p, q})
    assert (keys[p] == keys[q]) is _same_entry(tree, p, q)


@settings(_SETTINGS, max_examples=10)
@given(st.sampled_from(["real/f.txt", "real/sub/h.txt"]).flatmap(
    lambda t: st.tuples(st.just(t), _spellings(targets=(t,), tails=("",)), _spellings(targets=(t,), tails=("",)))))
@example(("real/f.txt", "real/f.txt", "lnk/f.txt"))
def test_v4a_edits_through_two_spellings_apply_in_order(tree, local_ops, case):
    target, first, second = case
    case_dir = Path(tempfile.mkdtemp(dir=tree))
    (case_dir / "real" / "sub").mkdir(parents=True)
    (case_dir / "lnk").symlink_to(case_dir / "real", target_is_directory=True)
    (case_dir / target).write_text("alpha\n")
    first, second = (f"{case_dir.name}/{spelled}" for spelled in (first, second))
    patch = (f"*** Begin Patch\n*** Update File: {first}\n@@\n-alpha\n+beta\n"
             f"*** Update File: {second}\n@@\n-beta\n+gamma\n*** End Patch")
    result = local_ops.patch_v4a(patch)
    assert result.error is None
    assert (case_dir / target).read_text() == "gamma\n"


@pytest.fixture()
def profile_home(tmp_path, monkeypatch) -> str:
    hermes_home = tmp_path / "hermes"
    (hermes_home / "home").mkdir(parents=True)
    monkeypatch.setenv("HERMES_HOME", str(hermes_home))
    monkeypatch.setenv("TERMINAL_HOME_MODE", "profile")
    return str(hermes_home / "home")


@_SETTINGS
@given(rest=st.text(alphabet="ab.-/\\", max_size=8), separator=st.sampled_from(["/", "\\"]), windows=st.booleans())
@example(rest="notes.txt", separator="\\", windows=True)
def test_tilde_names_the_task_home_whatever_the_separator(profile_home, rest, separator, windows):
    path = "~" + separator + rest
    expanded = _expand_tilde(respell_home_prefix(path, windows=windows))
    if separator == "/" or windows:
        assert expanded == os.path.join(profile_home, rest)
    else:
        assert expanded == path  # a POSIX name that merely starts with "~\\"
