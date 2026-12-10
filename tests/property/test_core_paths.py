"""Path rules (PP-07 containment, PP-09 Windows/WSL/MSYS, PP-11 `~`, PP-14 terminal.cwd): one rule
each, total over every spelling."""

from __future__ import annotations

import ntpath
import os
import posixpath
import tempfile
from pathlib import Path, PurePosixPath, PureWindowsPath

from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from hermes.core import paths
from hermes.core.paths import WinKind, WinPath

# --- PP-07: is P inside R ----------------------------------------------------------------------

_TREE = ["r", "r/a", "r/a/b", "r2", "r2/x", "s"]


def _build(base: Path) -> None:
    for d in _TREE:
        (base / d).mkdir(parents=True)
    (base / "r" / "out").symlink_to(base / "s")      # a link leaving r
    (base / "s" / "back").symlink_to(base / "r" / "a")  # a link into r from outside
    (base / "r" / "self").symlink_to(base / "r")


tails = st.lists(st.sampled_from(["a", "b", "..", ".", "", "out", "back", "self", "r", "r2", "x", "missing"]),
                 max_size=5).map("/".join)


def _inside_oracle(path: str, root: str) -> bool:
    real, real_root = PurePosixPath(os.path.realpath(path)), PurePosixPath(os.path.realpath(root))
    return real == real_root or real_root in real.parents


@settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.sampled_from(["r", "r/a", "r2", "s", "", "/"]), tails, st.booleans(), st.sampled_from(["", "/"]))
@example("/", "tmp/x", False, "")   # `_is_under("/tmp/x", "/")` was False for str and True for Path
@example("r", "../r2/x", False, "")  # the sibling sharing a prefix
def test_containment_is_one_rule_for_every_spelling(root_rel: str, tail: str, as_path: bool, trailing: str) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        _build(base)
        root = "/" if root_rel == "/" else str(base / root_rel) + trailing
        path = str(Path(root) / tail) if tail else root
        expected = _inside_oracle(path, root)
        assert paths.is_within(Path(path) if as_path else path, Path(root) if as_path else root) is expected
        assert paths.is_within(path, root) is paths.is_within(Path(path), Path(root))
        lexical, lexical_root = (PurePosixPath("/" + posixpath.normpath(p).lstrip("/")) for p in (path, root))
        assert paths.is_within(path, root, resolve=False) is (lexical == lexical_root or lexical_root in lexical.parents)


win_anchor = st.sampled_from(["C:\\", "c:/", "D:\\", "\\\\srv\\share\\", "\\\\SRV\\Share\\", "C:\\Users\\"])
win_part = st.sampled_from(["Users", "users", "a", "A", "..", ".", "", "a b", "x.txt"])


@settings(max_examples=500)
@given(win_anchor, st.lists(win_part, max_size=4), win_anchor, st.lists(win_part, max_size=4),
       st.sampled_from(["\\", "/"]))
@example("C:\\", [], "C:\\", ["x"], "\\")   # a drive root contains its drive (one separator, not two)
@example("C:\\", ["Users"], "c:/", ["users", "me"], "/")  # case and separators on Windows
def test_windows_containment_matches_path_identity(root_anchor: str, root_parts: list, path_anchor: str,
                                                   path_parts: list, sep: str) -> None:
    root = root_anchor + sep.join(root_parts)
    path = path_anchor + sep.join(path_parts)
    root_p, path_p = PureWindowsPath(ntpath.normpath(root)), PureWindowsPath(ntpath.normpath(path))
    expected = root_p == path_p or root_p in path_p.parents
    assert paths.contains(root, path, flavor=ntpath) is expected


# --- PP-09: Windows, WSL and MSYS spellings -----------------------------------------------------

letters = st.sampled_from("cCdDzZ")
segments = st.lists(st.sampled_from(["Users", "me", "a b", "x.txt", "", ".", "..", "dir"]), max_size=4)
seps = st.sampled_from(["\\", "/"])


@st.composite
def windows_paths(draw: st.DrawFn) -> str:
    sep = draw(seps)
    tail = sep.join(draw(segments)) + draw(st.sampled_from(["", sep]))
    form = draw(st.sampled_from(["drive", "drive_rel", "bare_drive", "long", "long_unc", "unc", "wsl", "wsl_new",
                                 "rooted", "relative"]))
    letter, distro = draw(letters), draw(st.sampled_from(["Ubuntu", "Debian-12"]))
    return {
        "drive": f"{letter}:{sep}{tail}", "drive_rel": f"{letter}:{tail}", "bare_drive": f"{letter}:",
        "long": f"\\\\?\\{letter}:\\{tail}", "long_unc": f"\\\\?\\UNC\\srv\\share\\{tail}",
        "unc": f"\\\\srv\\share{sep}{tail}", "wsl": f"\\\\wsl$\\{distro}{sep}{tail}",
        "wsl_new": f"\\\\wsl.localhost\\{distro}{sep}{tail}", "rooted": f"{sep}{tail}", "relative": tail or "x",
    }[form]


@settings(max_examples=500)
@given(windows_paths())
@example("C:foo")                    # the MSYS translator made this /c/foo
@example("\\\\wsl.localhost\\Ubuntu")  # no trailing separator: was passed through as the raw UNC
@example("\\\\?\\C:\\Users\\me")
def test_every_translator_agrees_and_round_trips(raw: str) -> None:
    parsed = WinPath.parse(raw)
    wsl, msys, native = parsed.to_wsl(), parsed.to_msys(), parsed.to_windows()
    if wsl is not None or msys is not None:
        assert native is not None
        assert ntpath.isabs(native)
    if parsed.kind is not WinKind.DEVICE:
        assert (native is not None) == ntpath.isabs(raw)  # a fixed meaning exactly when Windows sees one
    if parsed.kind in (WinKind.DRIVE_RELATIVE, WinKind.ROOTED, WinKind.RELATIVE, WinKind.DEVICE):
        assert wsl is None and msys is None  # no fixed meaning: refused, never invented
    if parsed.kind is WinKind.DRIVE:
        assert wsl is not None and msys is not None and native is not None
        assert paths.from_wsl(wsl) == parsed == paths.from_msys(msys)
        assert WinPath.parse(native) == parsed
        assert PureWindowsPath(native) == PureWindowsPath(ntpath.normpath(native))
    if parsed.kind in (WinKind.UNC, WinKind.WSL):
        assert native is not None
        assert WinPath.parse(native) == parsed
    assert WinPath.parse(raw.replace("/", "\\")) == parsed  # separators never matter
    if raw.replace("/", "\\").lower().startswith(("\\\\wsl$\\", "\\\\wsl.localhost\\")):
        assert wsl is not None  # any spelling of a distro path reaches the distro


# --- PP-11: `~` means the task's home whatever the separator ----------------------------------

@settings(max_examples=300)
@given(st.sampled_from(["/srv/sandbox/home", "/home/u/.hermes/profiles/w/home"]),
       st.lists(st.sampled_from(["notes.txt", "a", "b c"]), max_size=3), st.booleans())
@example("/h", ["notes.txt"], True)
def test_tilde_names_one_directory_with_either_separator(home: str, parts: list, nt: bool) -> None:
    task = paths.TaskHome(home)
    rest = "/".join(parts)
    forward = task.expand("~/" + rest if rest else "~", nt=nt)
    flavor = ntpath if nt else posixpath
    assert flavor.normpath(forward) == flavor.normpath(flavor.join(home, rest) if rest else home)
    if nt:  # `~\\x` and `~/x` are one file on Windows
        assert ntpath.normpath(task.expand("~\\" + rest.replace("/", "\\"), nt=True)) == ntpath.normpath(forward)
    assert task.expand("x/~/y", nt=nt) == "x/~/y"


# --- PP-14: every surface reads terminal.cwd the same way --------------------------------------

cwd_values = st.one_of(
    st.tuples(st.sampled_from(sorted(paths.CWD_PLACEHOLDERS)), st.sampled_from(["", " ", "\t"]),
              st.sampled_from([str.lower, str.upper])).map(lambda t: t[1] + t[2](t[0]) + t[1]),
    st.sampled_from(["/srv/work", "/srv/work/", "/srv//work/.", "~", "~/proj", "rel/dir", "../up", None]),
)


@settings(max_examples=300)
@given(cwd_values)
@example("./")
@example("AUTO")
@example(" auto")  # three values the gateway kept as relative cwds while the file tools treated them as unset
def test_terminal_cwd_has_one_meaning(value: str | None) -> None:
    home = paths.TaskHome("/home/u")
    try:
        parsed = paths.parse_cwd(value, home, nt=False)
    except ValueError:
        assert isinstance(value, str) and value.strip().lower() not in paths.CWD_PLACEHOLDERS
        assert not posixpath.isabs(home.expand(value.strip(), nt=False))
        return
    if value is None or value.strip().lower() in paths.CWD_PLACEHOLDERS:
        assert parsed is paths.Placeholder.LAUNCH
    else:
        assert isinstance(parsed, paths.Absolute) and posixpath.isabs(parsed.path)
        assert paths.parse_cwd(parsed.path, home, nt=False) == parsed  # idempotent
    with tempfile.TemporaryDirectory() as launch:
        chosen = paths.effective_cwd(parsed, launch)
        assert os.path.isdir(chosen)  # a deleted or placeholder cwd falls back to the launch dir
