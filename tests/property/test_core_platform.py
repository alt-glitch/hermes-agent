"""Executable lookup (PP-12) and container detection (#58135).

PP-12: a bare program name never resolves to a file in the cwd unless PATH lists the cwd; a
relative or empty entry resolves against the child's cwd, the same at every call site and on every
Python version. Windows rules run on any host through the pure `find` over a fake filesystem;
POSIX rules run on real temp trees against CPython's own `shutil.which` (POSIX has no implicit
cwd entry on any version, so CPython is the oracle there).
"""

from __future__ import annotations

import contextlib
import ntpath
import os
import posixpath
import shutil
import stat
import tempfile
from pathlib import Path

import pytest
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from hermes_core import platform
from hermes_core.platform import DEFAULT_PATHEXT, DEFAULT_POSIX_PATH, Search, find, which

PURE = settings(max_examples=400, deadline=None)
REAL = settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.too_slow])

# --- Windows: the pure rule against a model of CPython 3.12's which -------------------------

NT_CWD = "C:\\w"
NT_DIRS = ["C:\\a", "C:\\b", "C:\\w", "C:\\w\\bin", "D:\\x", "\\\\srv\\share\\t"]
NT_FILES = ["git", "git.exe", "GIT.CMD", "git.bat", "git.", "tool.bat", "tool.bat.exe", "x.y", "x.y.EXE"]
# Spellings of the cwd as an entry: listing them is the user asking for the cwd.
NT_CWD_ENTRIES = [".", "C:\\w", "c:\\W", "C:/w", "C:\\w\\"]
NT_OTHER_ENTRIES = ["C:\\a", "c:\\A", "C:/a", "C:\\a\\", "\\a", "bin", ".\\bin", "BIN", "D:\\x", "D:x",
                    "\\\\srv\\share\\t", "C:\\missing", ""]
NT_PATHEXTS = [None, "", ".EXE;.CMD", ".exe;.bat;.", ";;", ".COM;.EXE;.BAT;.CMD", ".Cmd"]
NT_NAMES = ["git", "GIT", "git.exe", "Git.Cmd", "tool.bat", "tool", "x.y", "x"]
NT_QUALIFIED = ["bin\\git", "C:\\a\\git", ".\\git", "\\a\\git", "C:\\w\\bin\\tool.bat"]


def nt_view(files: frozenset[str]):
    return lambda path: ntpath.normcase(ntpath.normpath(path)) in files


def which_312_nt(cmd: str, path: str, pathext: str | None, cwd: str, files: frozenset[str]) -> str | None:
    """CPython 3.12+ `shutil.which(cmd, path=path)` on Windows with NoDefaultCurrentDirectoryInExePath
    set, run with its process cwd at *cwd*, the answer made absolute. One intended deviation: empty
    PATH entries are gaps, not the cwd (PowerShell and Go read them so; 3.12 joins them to the cwd)."""
    dirname, cmd = ntpath.split(cmd)
    if dirname:
        dirs = [dirname]
    else:
        if not path:
            return None
        dirs = [entry for entry in path.split(";") if entry]  # the deviation
        # NeedCurrentDirectoryForExePath is False with the switch set: no "." is inserted.
    exts = [ext.rstrip(".") for ext in (pathext or DEFAULT_PATHEXT).split(";") if ext]
    names = [cmd + ext for ext in exts]
    if any(cmd.upper().endswith(ext.upper()) for ext in exts):
        names.insert(0, cmd)
    seen: set[str] = set()
    for directory in dirs:
        if ntpath.normcase(directory) in seen:
            continue
        seen.add(ntpath.normcase(directory))
        for name in names:
            candidate = ntpath.join(cwd, ntpath.join(directory, name))
            if ntpath.normcase(ntpath.normpath(candidate)) in files:
                return candidate
    return None


nt_files = st.frozensets(st.sampled_from([ntpath.normcase(f"{d}\\{f}") for d in NT_DIRS for f in NT_FILES]))
nt_path = st.lists(st.sampled_from(NT_CWD_ENTRIES + NT_OTHER_ENTRIES), max_size=6).map(";".join)


def same_nt(a: str | None, b: str | None) -> bool:
    return (a is None) == (b is None) and (a is None or ntpath.normcase(ntpath.normpath(a)) ==
                                            ntpath.normcase(ntpath.normpath(b or "")))


@PURE
@given(st.sampled_from(NT_NAMES + NT_QUALIFIED), nt_path, st.sampled_from(NT_PATHEXTS), nt_files)
@example("git", "C:\\a;", None, frozenset({"c:\\w\\git.exe"}))       # trailing ";" is not the cwd
@example("git", "C:\\a", None, frozenset({"c:\\w\\git.exe"}))        # 3.11 searched the cwd first
@example("git.exe", "bin", ".EXE", frozenset({"c:\\w\\bin\\git.exe"}))
@example("tool.bat", "C:\\a", None, frozenset({"c:\\a\\tool.bat.exe"}))  # 3.12 tries suffixes after the name
def test_windows_lookup_is_python_312_without_the_implicit_cwd(name, path, pathext, files) -> None:
    found = find(name, Search.parse(path, pathext, nt=True), NT_CWD, nt_view(files))
    assert same_nt(found, which_312_nt(name, path, pathext, NT_CWD, files))
    drive, rest = ntpath.splitdrive(found or "C:\\")
    assert drive and rest[:1] in "\\/"  # absolute: a spawn of it never searches again


@PURE
@given(st.sampled_from(NT_NAMES), st.lists(st.sampled_from(NT_OTHER_ENTRIES), max_size=6).map(";".join),
       st.sampled_from(NT_PATHEXTS), nt_files, st.sampled_from(NT_FILES))
@example("git", "C:\\a;", None, frozenset(), "git.exe")
def test_windows_program_planted_in_the_cwd_never_wins_unless_path_lists_it(name, path, pathext, files, planted) -> None:
    search = Search.parse(path, pathext, nt=True)
    before = find(name, search, NT_CWD, nt_view(files))
    after = find(name, search, NT_CWD, nt_view(files | {ntpath.normcase(f"{NT_CWD}\\{planted}")}))
    assert after == before


# --- POSIX: the pure rule on fake trees ------------------------------------------------------

PX_CWD = "/w"
PX_DIRS = ["/a", "/b", "/w", "/w/bin"]
PX_OTHER_ENTRIES = ["/a", "/a/", "//a", "/b", "bin", "./bin", "/w/bin", "/missing", "x/y"]
px_files = st.frozensets(st.sampled_from([f"{d}/{f}" for d in PX_DIRS for f in ("git", "tool")]))


@PURE
@given(st.sampled_from(["git", "tool"]), st.lists(st.sampled_from(PX_OTHER_ENTRIES), max_size=6).map(":".join),
       px_files, st.sampled_from(["git", "tool"]))
def test_posix_program_planted_in_the_cwd_never_wins_unless_path_lists_it(name, path, files, planted) -> None:
    def view(extra: frozenset[str]):
        return lambda p: posixpath.normpath(p) in files | extra

    search = Search.parse(path, nt=False)
    assert find(name, search, PX_CWD, view(frozenset())) == find(name, search, PX_CWD, view(frozenset({f"/w/{planted}"})))


RELATIVE_POOLS = {False: ["bin", "sub/bin", ".", "", "/a"], True: ["bin", "sub\\bin", ".", "", "C:\\a"]}


@PURE
@given(st.booleans(), st.sampled_from(["git", "git.exe"]), st.lists(st.integers(0, 4), max_size=5))
@example(False, "git", [0])
@example(True, "git", [0])
def test_relative_entries_resolve_against_the_childs_cwd(nt, name, picks) -> None:
    """Spelling each relative entry as the directory it names under the child's cwd changes nothing,
    and the same tree under any other directory is never consulted."""
    flavor, cwd, other = (ntpath, "C:\\w", "C:\\o") if nt else (posixpath, "/w", "/o")
    entries = [RELATIVE_POOLS[nt][i] for i in picks]
    tree = {flavor.normcase(flavor.join(base, d, f)) for base in (cwd, other, "C:\\a" if nt else "/a")
            for d in ("bin", "sub/bin", ".") for f in ("git", "git.exe")}

    def view(p: str) -> bool:
        return flavor.normcase(flavor.normpath(p)) in tree

    def spelled_absolute(entry: str) -> str:
        return entry if entry.startswith(("/", "C:\\")) or (nt and not entry) else flavor.join(cwd, entry)

    sep = ";" if nt else ":"
    relative = find(name, Search.parse(sep.join(entries), nt=nt), cwd, view)
    absolute = find(name, Search.parse(sep.join(map(spelled_absolute, entries)), nt=nt), other, view)
    assert (relative is None) == (absolute is None)
    assert relative is None or flavor.normpath(relative) == flavor.normpath(absolute or "")
    assert relative is None or not flavor.normcase(relative).startswith(flavor.normcase(other))


# --- POSIX: real trees against CPython's which -----------------------------------------------

PX_REAL_ENTRIES = ["@a", "@b", "@w", "@w/bin", "@a/", "bin", "./bin", ".", "", "../a", "missing", "@missing"]
real_files = st.dictionaries(st.sampled_from([f"{d}/{f}" for d in ("a", "b", "w", "w/bin") for f in ("git", "tool")]),
                             st.sampled_from(["exec", "plain", "dir"]), max_size=8)


def build(root: Path, files: dict[str, str]) -> None:
    for d in ("a", "b", "w/bin", "other"):
        (root / d).mkdir(parents=True, exist_ok=True)
    for rel, kind in files.items():
        target = root / rel
        if kind == "dir":
            target.mkdir()
        else:
            target.write_text("#!/bin/sh\n")
            target.chmod(stat.S_IRWXU if kind == "exec" else stat.S_IRUSR | stat.S_IWUSR)


@REAL
@given(st.sampled_from(["git", "tool", "./git", "bin/tool", "nope"]), st.lists(st.sampled_from(PX_REAL_ENTRIES), max_size=6),
       real_files)
@example("git", ["missing", ""], {"w/git": "exec"})  # POSIX spells "." as an empty entry
@example("git", ["bin"], {"w/bin/git": "exec"})   # relative entries follow the child's cwd
def test_posix_lookup_matches_cpython_run_in_the_childs_cwd(name, entries, files) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(os.path.realpath(tmp))
        build(root, files)
        path = ":".join(e.replace("@", f"{root}/", 1) if e.startswith("@") else e for e in entries)
        cwd = str(root / "w")
        with contextlib.chdir(cwd):
            oracle = shutil.which(name, path=path)
        with contextlib.chdir(root / "other"):  # this process's cwd is not the child's
            found = which(name, Search.parse(path, nt=False), cwd=cwd)
        assert (found is None) == (oracle is None)
        if found is not None:
            assert found.startswith("/")
            assert os.path.normpath(found) == os.path.normpath(os.path.join(cwd, oracle or ""))


@REAL
@given(st.lists(st.sampled_from(PX_REAL_ENTRIES), max_size=5), real_files)
@example(["bin", "@a"], {"w/bin/git": "exec", "a/git": "exec"})
def test_every_call_site_resolves_git_by_the_one_rule(entries, files) -> None:
    from hermes_platform.resolver import LookupContext, locate_command
    from hermes_platform.resolver.git import inspect_git

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(os.path.realpath(tmp))
        build(root, files)
        path = ":".join(e.replace("@", f"{root}/", 1) if e.startswith("@") else e for e in entries)
        cwd = str(root / "w")
        with contextlib.chdir(root / "other"):
            expected = which("git", Search.parse(path, nt=False), cwd=cwd)
            assert inspect_git({"PATH": path}, cwd=cwd).raw_path == expected
            here = which("git", Search.parse(path, nt=False))
            assert locate_command("git", LookupContext(path=path)).command == ((here,) if here else ())
        with contextlib.chdir(root / "w"):  # a known dir that did not expand names nothing, not cwd/bin
            assert not locate_command("git", LookupContext(path=""), known_dirs=("bin", "$HERMES_NO_SUCH_VAR")).found


@REAL
@given(st.lists(st.sampled_from(["@a", "@b", "bin", ".", "", "../a"]), max_size=5), real_files)
def test_a_removed_working_directory_leaves_only_absolute_entries(entries, files) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(os.path.realpath(tmp))
        build(root, files)
        path = ":".join(e.replace("@", f"{root}/", 1) if e.startswith("@") else e for e in entries)
        anchored = ":".join(e for e in path.split(":") if e.startswith("/"))
        (root / "gone").mkdir()
        with contextlib.chdir(root / "gone"):
            (root / "gone").rmdir()
            found = which("git", Search.parse(path, nt=False))
        assert found == (which("git", Search.parse(anchored, nt=False)) if anchored else None)


# --- which environment a child searches -----------------------------------------------------

env_keys = st.sampled_from(["PATH", "Path", "path", "PATHEXT", "PathExt", "HOME"])
env_values = st.sampled_from(["", "/x", "C:\\x;D:\\y", ".EXE", ".BAT;.CMD"])


def environs():
    """Environments with at most one spelling per variable, as a Windows environment block holds."""
    return st.dictionaries(env_keys, env_values, max_size=4).map(
        lambda env: {k: v for k, v in env.items() if [o.upper() for o in env].count(k.upper()) == 1})


@PURE
@given(st.booleans(), environs(), environs())
def test_child_search_reads_the_childs_environment_the_way_the_os_does(nt, child, parent) -> None:
    def get(env: dict[str, str], key: str) -> str | None:
        return next((v for k, v in env.items() if (k.upper() if nt else k) == key), None)

    path = get(child, "PATH")
    if path is None:
        path = (get(parent, "PATH") or "") if nt else DEFAULT_POSIX_PATH
    pathext = (get(child, "PATHEXT") or get(parent, "PATHEXT")) if nt else None
    assert Search.for_child(child, parent=parent, nt=nt) == Search.parse(path, pathext, nt=nt)


# --- containers (#58135) --------------------------------------------------------------------

MARKERS = ["kubepods", "containerd", "crio"]
host_pid1_cgroup = st.sampled_from(["0::/", "0::/init.scope", "1:name=systemd:/init.scope\n0::/init.scope",
                                    "12:pids:/init.scope\n11:memory:/"])
container_pid1_cgroup = st.sampled_from(["12:pids:/docker/0123abcd", "0::/kubepods/besteffort/pod1/abc",
                                         "1:name=systemd:/lxc/box", "0::/system.slice/crio-abc.scope",
                                         "4:cpu:/podman/xyz"])
word = st.text("abcdefgh123", min_size=1, max_size=6)


def mount(mount_id: int, point: str, fstype: str, source: str, options: str) -> str:
    return f"{mount_id} 1 0:{mount_id} / {point} rw,relatime shared:{mount_id} - {fstype} {source} {options}"


host_root = st.builds(lambda fs, src: mount(22, "/", fs, src, "rw"), st.sampled_from(["ext4", "btrfs", "xfs"]),
                      word.map(lambda w: f"/dev/{w}"))
# What a host that runs containers lists besides its own root: their rootfs and pod volumes.
guest_mounts = st.lists(st.builds(
    lambda i, m, w: mount(100 + i, f"/run/{m}/io.{m}.runtime.v2.task/k8s.io/{w}/rootfs", "overlay", "overlay",
                          f"rw,lowerdir=/var/lib/{m}/snapshots/{w}/fs"),
    st.integers(0, 50), st.sampled_from(MARKERS), word), max_size=5)
container_root = st.builds(lambda m, w: mount(500, "/", "overlay", "overlay", f"rw,lowerdir=/var/lib/{m}/{w}/fs"),
                           st.sampled_from(MARKERS), word)


def host_view(cgroup: str, mountinfo: str, files: frozenset[str] = frozenset()):
    texts = {"/proc/1/cgroup": cgroup, "/proc/self/mountinfo": mountinfo}
    return (lambda p: p in files), (lambda p: texts.get(p, ""))


@PURE
@given(host_pid1_cgroup, host_root, guest_mounts, st.randoms())
def test_a_host_that_runs_containers_is_not_one(cgroup, root, guests, rnd) -> None:
    lines = [root, *guests]
    rnd.shuffle(lines)
    exists, read = host_view(cgroup, "\n".join(lines))
    assert platform.container_in({"HOME": "/root"}, exists, read) is False


@PURE
@given(st.sampled_from(["env", "dockerenv", "containerenv", "cgroup", "root_mount"]), host_pid1_cgroup,
       container_pid1_cgroup, host_root, container_root, guest_mounts, st.randoms())
def test_every_container_evidence_is_enough(evidence, host_cgroup, guest_cgroup, h_root, c_root, guests, rnd) -> None:
    lines = [c_root if evidence == "root_mount" else h_root, *guests]
    rnd.shuffle(lines)
    files = {"dockerenv": frozenset({"/.dockerenv"}), "containerenv": frozenset({"/run/.containerenv"})}.get(evidence, frozenset())
    exists, read = host_view(guest_cgroup if evidence == "cgroup" else host_cgroup, "\n".join(lines), files)
    environ = {"KUBERNETES_SERVICE_HOST": "10.0.0.1"} if evidence == "env" else {}
    assert platform.container_in(environ, exists, read) is True


@PURE
@given(environs(), st.sampled_from(["", "10.0.0.1"]), st.sampled_from(["", "0.118.0"]))
def test_runtime_predicates_read_only_the_environment_they_are_given(environ, k8s, termux) -> None:
    """A variable published into this process after start-up (a home's .env) never decides."""
    given = {**environ, **({"KUBERNETES_SERVICE_HOST": k8s} if k8s else {}), **({"TERMUX_VERSION": termux} if termux else {})}
    exists, read = host_view("0::/init.scope", mount(22, "/", "ext4", "/dev/sda1", "rw"))
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("KUBERNETES_SERVICE_HOST", "10.9.9.9")
        patch.setenv("TERMUX_VERSION", "0.1")
        patch.setenv("PREFIX", "/data/data/com.termux/files/usr")
        assert platform.container_in(given, exists, read) is bool(k8s)
        assert platform.is_termux(given) is bool(termux)
