"""File tools on the terminal's filesystem. Only the backend knows where a relative path lives."""

import base64
import hashlib
import json
import os
import shutil
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from hermes.core.config.store import Config
from hermes.core.home import Home
from hermes.model import ToolCall
from hermes.tools import ConversationState, SurfaceContext, ToolContext, build_surface
from hermes.tools.exec import policy
from hermes.tools.exec.backends import Capabilities
from hermes.tools.exec.backends.local import Local
from hermes.tools.exec.environment import Environment
from hermes.tools.files.patch import patch
from hermes.tools.files.read import read_file
from hermes.tools.files.search import search_files
from hermes.tools.files.write import write_file
from hermes.tools.registry import dispatch
from hermes.tools.registry.types import Workdir

pytestmark = pytest.mark.platforms("posix")


class Confined(Local):
    name = "ssh"
    caps = Capabilities(isolated=True, host_files=False, pty=False, stdin=False)


def _mount(ctx: ToolContext, root: Path, *, python: bool = True, path: str | None = None) -> None:
    env = {"HOME": str(root), "PATH": path or (os.environ["PATH"] if python else "/nonexistent")}
    backend = Confined(bash="/bin/bash", env=env, skill_env={}, scratch=str(root), home=str(root))
    ctx.state.extra["exec.environment"] = Environment(backend, policy(ctx.config, ctx.environ), str(root))


def _context(root: Path) -> ToolContext:
    host, guest = root / "host", root / "sandbox"
    host.mkdir()
    guest.mkdir()
    env = {"HOME": str(host), "TERMINAL_ENV": "ssh", "PATH": os.environ["PATH"]}
    ctx = ToolContext(Home.at(host / ".hermes"), host, env, Config({}), "s", "cli", ConversationState())
    _mount(ctx, guest)
    return ctx


def test_all_file_tools_follow_backend_through_dispatch(tmp_path: Path) -> None:
    ctx = _context(tmp_path)
    sandbox = tmp_path / "sandbox"
    (sandbox / "a.txt").write_bytes(b"alpha\nbeta\n")
    (ctx.cwd / "a.txt").write_bytes(b"host only")
    surface = build_surface(SurfaceContext("cli", "gpt-5", "openai", False, ctx.config, ctx.environ,
                                           enabled_toolsets=("file",), assume_available=True))

    def call(tool: str, **args: object) -> dict:
        return json.loads(dispatch.run(ToolCall("1", tool, json.dumps(args)), surface, ctx).outcome.content)

    assert call("read_file", path="~/a.txt", offset=-1)["content"] == "2|beta"
    assert call("write_file", path="a.txt", content="stale")["stale_write_blocked"]
    assert call("read_file", path="a.txt", limit=1)["content"] == "1|alpha"
    assert call("write_file", path="a.txt", content="alpha\nbeta\n")["verified"]
    assert call("patch", path="a.txt", old_string="beta", new_string="delta")["success"]
    body = "*** Move File: a.txt -> folder/b.txt\n*** Update File: folder/b.txt\n-alpha\n+first"
    assert call("patch", patch=body)["success"]
    assert (sandbox / "folder/b.txt").read_bytes() == b"first\ndelta\n"
    assert call("search_files", pattern="delta")["matches"] == [
        {"path": str(sandbox / "folder/b.txt"), "line": 2, "content": "delta"}]
    assert call("search_files", pattern="*.txt", target="files")["files"] == [str(sandbox / "folder/b.txt")]
    assert call("search_files", pattern="delta", output_mode="count")["counts"] == {str(sandbox / "folder/b.txt"): 1}
    assert call("search_files", pattern="delta", output_mode="files_only")["files"] == [str(sandbox / "folder/b.txt")]
    unusual = "quote'$(false).txt"
    assert call("write_file", path=unusual, content="'$(false)'")["verified"]
    assert (sandbox / unusual).read_bytes() == b"'$(false)'"
    assert list(ctx.cwd.iterdir()) == [ctx.cwd / "a.txt"] and (ctx.cwd / "a.txt").read_bytes() == b"host only"


def test_an_interpreter_named_python_serves_where_there_is_no_python3(tmp_path: Path) -> None:
    """main runs its Python snippets with `python3`, then `python` (tools/file_operations.py `_exec_python_snippet`):
    a Windows Python from python.org is `python` (its `python3` is the Store's stub), so is many a container's."""
    ctx = _context(tmp_path)
    tools, windows_apps = tmp_path / "only-python", tmp_path / "WindowsApps"
    tools.mkdir()
    windows_apps.mkdir()
    (tools / "python").symlink_to(sys.executable)
    stub = windows_apps / "python3"   # the Store's alias: it never runs a program
    stub.write_text("#!/bin/sh\necho 'Python was not found; run without arguments to install from the Microsoft "
                    "Store' >&2\nexit 9009\n")
    stub.chmod(0o755)
    _mount(ctx, tmp_path / "sandbox", path=f"{windows_apps}:{tools}")
    (tmp_path / "sandbox" / "a.txt").write_bytes(b"alpha\n")
    assert json.loads(read_file({"path": "a.txt"}, ctx))["content"] == "1|alpha"
    assert json.loads(write_file({"path": "b.txt", "content": "beta\n"}, ctx))["verified"]
    assert (tmp_path / "sandbox" / "b.txt").read_bytes() == b"beta\n"


# What main's shell file operations use there (tools/file_operations.py), and nothing else: no Python, no ripgrep.
_SHELL_TOOLS = ("base64", "cat", "chmod", "cut", "find", "grep", "head", "ln", "mkdir", "mktemp", "mv", "od",
                "readlink", "rm", "sed", "sha256sum", "stat", "tail", "tr", "wc")


def _shell_only(tmp_path: Path) -> str:
    tools = tmp_path / "shell-tools"
    tools.mkdir()
    for name in _SHELL_TOOLS:
        found = shutil.which(name)
        assert found, name
        (tools / name).symlink_to(found)
    return str(tools)


def test_reads_where_there_is_no_python_answer_as_the_python_peer_does(tmp_path: Path) -> None:
    """main reads files on a sandbox with shell commands only (a slim image, a host or a Windows Git Bash with no
    Python): every read here answers byte for byte what the Python peer answers for the same files."""
    sandbox = tmp_path / "sandbox"
    sandbox.mkdir()
    (sandbox / "notes.txt").write_bytes(b"alpha\nbeta\ngamma\n")
    (sandbox / "no-newline.txt").write_bytes(b"one\ntwo")
    (sandbox / "bom.txt").write_bytes(b"\xef\xbb\xbfhello\n")
    (sandbox / "long.txt").write_bytes(b"x" * 9000 + b"\n" + "é".encode() * 5000 + b"\n")
    (sandbox / "empty.txt").write_bytes(b"")
    (sandbox / "blob.bin.txt").write_bytes(b"\x89PNG\r\n\x1a\n" + bytes(range(256)))
    (sandbox / "pic.png").write_bytes(b"\x89PNG")
    (sandbox / "sub dir").mkdir()
    (sandbox / "sub dir" / "inner.md").write_text("inner\n")
    (sandbox / ".hidden").write_text("h\n")
    (sandbox / "link.txt").symlink_to(sandbox / "notes.txt")
    (sandbox / "dangling").symlink_to(sandbox / "nowhere")
    (sandbox / ".hermes").mkdir()
    (sandbox / ".hermes" / ".env").write_text("OPENAI_API_KEY=sk-remote\n")
    calls = [{"path": "notes.txt"}, {"path": "notes.txt", "offset": 2, "limit": 1}, {"path": "notes.txt", "offset": -2},
             {"path": "notes.txt", "offset": 9}, {"path": "no-newline.txt"}, {"path": "bom.txt"},
             {"path": "long.txt"}, {"path": "empty.txt"}, {"path": "blob.bin.txt"}, {"path": "pic.png"},
             {"path": "."}, {"path": "sub dir"}, {"path": "~/sub dir/inner.md"}, {"path": "notes.text"},
             {"path": "link.txt"}, {"path": "dangling"}, {"path": "~/.hermes/.env"}, {"path": "/proc/version"},
             {"path": str(sandbox / "notes.txt")}]

    def reads(path: str | None) -> list[dict]:
        out = []
        for args in calls:
            (root := tmp_path / f"run-{len(out)}-{path is None}").mkdir()
            ctx = _context(root)
            _mount(ctx, sandbox, path=path)
            out.append(json.loads(read_file(args, ctx)))
        return out

    theirs, ours = reads(None), reads(_shell_only(tmp_path))
    assert [answer.get("error", "") for answer in ours][:2] == ["", ""]
    assert ours == theirs


def test_writes_where_there_is_no_python_answer_and_land_as_the_python_peers_do(tmp_path: Path) -> None:
    """write_file, patch and V4A batches (new, overwritten, moved, deleted, refused) with a PATH of main's shell tools
    only: the same answers and the same files as through the Python peer."""
    sandbox = tmp_path / "sandbox"
    surface = build_surface(SurfaceContext("cli", "gpt-5", "openai", False, Config({}), {},
                                           enabled_toolsets=("file",), assume_available=True))

    def seed() -> None:
        if sandbox.exists():
            shutil.rmtree(sandbox)
        sandbox.mkdir()
        (sandbox / "a.txt").write_bytes(b"alpha\nbeta\n")
        (sandbox / "crlf.txt").write_bytes(b"one\r\ntwo\r\n")
        (sandbox / "run.sh").write_bytes(b"echo hi\n")
        (sandbox / "run.sh").chmod(0o755)
        (sandbox / "gone.txt").write_bytes(b"bye\n")
        (sandbox / "blob.dat").write_bytes(b"\x00\x01binary")
        (sandbox / "link.txt").symlink_to(sandbox / "a.txt")
        (sandbox / ".hermes").mkdir()
        (sandbox / ".hermes" / ".env").write_text("KEY=1\n")

    steps: list[tuple[str, dict[str, object]]] = [
        ("write_file", {"path": "new/dir/fresh.txt", "content": "fresh\n"}),
        ("write_file", {"path": "a.txt", "content": "stale"}),
        ("read_file", {"path": "a.txt"}),
        ("write_file", {"path": "a.txt", "content": "alpha\nbeta\ngamma\n"}),
        ("patch", {"path": "a.txt", "old_string": "gamma", "new_string": "delta"}),
        ("patch", {"path": "crlf.txt", "old_string": "two", "new_string": "three"}),
        ("patch", {"path": "run.sh", "old_string": "hi", "new_string": "there"}),
        ("patch", {"path": "a.txt", "old_string": "missing", "new_string": "x"}),
        ("patch", {"path": "blob.dat", "old_string": "binary", "new_string": "x"}),
        ("patch", {"path": "link.txt", "old_string": "alpha", "new_string": "ALPHA"}),
        ("patch", {"patch": "*** Begin Patch\n*** Move File: a.txt -> moved/b.txt\n*** Update File: moved/b.txt\n"
                            "-beta\n+BETA\n*** Delete File: gone.txt\n*** Add File: added.txt\n+added\n"
                            "*** End Patch"}),
        ("write_file", {"path": "quote'$(false).txt", "content": "'$(false)'"}),
        ("write_file", {"path": "~/.hermes/.env", "content": "KEY=2\n"}),
        ("write_file", {"path": "/etc/hermes-shell-peer-test", "content": "no"}),
    ]

    def run(path: str | None) -> tuple[list[dict], dict[str, bytes], dict[str, int]]:
        seed()
        (root := tmp_path / f"ctx-{path is None}").mkdir()
        ctx = _context(root)
        _mount(ctx, sandbox, path=path)
        answers = [json.loads(dispatch.run(ToolCall("1", tool, json.dumps(args)), surface, ctx).outcome.content)
                   for tool, args in steps]
        files = {str(p.relative_to(sandbox)): p.read_bytes() for p in sorted(sandbox.rglob("*"))
                 if p.is_file() and not p.is_symlink()}
        modes = {name: (sandbox / name).stat().st_mode & 0o777 for name in files}
        return answers, files, modes

    theirs, ours = run(None), run(_shell_only(tmp_path))
    assert ours[0][0].get("verified") and "error" not in ours[0][3]
    assert ours == theirs


@pytest.mark.parametrize("python", [True, False])
def test_an_entry_changed_since_it_was_read_is_never_overwritten(tmp_path: Path, python: bool) -> None:
    """Both peers publish only over what the caller saw: a file changed, made or replaced by a link since the
    snapshot keeps what it has, and the caller is told to read again."""
    from hermes.tools.files import remote

    ctx = _context(tmp_path)
    sandbox = tmp_path / "sandbox"
    _mount(ctx, sandbox, path=None if python else _shell_only(tmp_path))
    peer = remote.Peer(ctx.state.extra["exec.environment"], ctx)
    (sandbox / "doc").write_bytes(b"seen")
    seen = {"sha": hashlib.sha256(b"seen").hexdigest()}
    cases = [("doc", b"changed", seen), ("made", b"someone's", {"absent": True}), ("doc", None, seen)]
    for name, now, expected in cases:
        if now is None:
            (sandbox / "doc").unlink()
            (sandbox / "doc").symlink_to(sandbox / "made")
        else:
            (sandbox / name).write_bytes(now)
        with pytest.raises(ValueError, match=r"changed since patch validation|changed while writing"):
            peer.request("apply", name, entry=False, resolved=str(sandbox / name), expected=expected,
                         data=base64.b64encode(b"mine").decode(), approved=[])
    assert (sandbox / "made").read_bytes() == b"someone's" and (sandbox / "doc").is_symlink()
    assert ctx.state.extra["exec.environment"].python_peer is python


@pytest.mark.parametrize("shell", [False, True])
def test_search_without_ripgrep_there_answers_with_find_and_grep_as_main_does(tmp_path: Path, shell: bool) -> None:
    """main searches a sandbox with rg when it is there, else with find and grep -nHE (hidden folders pruned); a
    protected file's rows are never shown. The same rows with or without ripgrep (and without Python)."""
    ctx = _context(tmp_path)
    sandbox = tmp_path / "sandbox"
    tools = _shell_only(tmp_path)
    if not shell:
        (Path(tools) / "rg").symlink_to(shutil.which("rg") or "rg")
        (Path(tools) / "python3").symlink_to(sys.executable)
    _mount(ctx, sandbox, path=tools)
    (sandbox / "src").mkdir()
    (sandbox / "src" / "a.py").write_text("x = 1\nTODO: one\ny = 2\n")
    (sandbox / "src" / "b.txt").write_text("nothing\n")
    (sandbox / "notes.md").write_text("todo later\nTODO: two\n")
    (sandbox / ".cache").mkdir()
    (sandbox / ".cache" / "c.py").write_text("TODO: hidden\n")
    (sandbox / ".hermes").mkdir()
    (sandbox / ".hermes" / ".env").write_text("TODO=secret\n")
    (sandbox / ".hermes" / "auth.json").write_text('{"token": "secret"}\n')

    def search(**args: object) -> dict:
        return json.loads(search_files(args, replace(ctx, state=ctx.state)))

    matches = search(pattern="TODO")["matches"]
    assert sorted((m["path"], m["line"], m["content"]) for m in matches) == [
        (str(sandbox / "notes.md"), 2, "TODO: two"), (str(sandbox / "src/a.py"), 2, "TODO: one")]
    assert sorted(search(pattern="(?i)todo", output_mode="count")["counts"].items()) == [
        (str(sandbox / "notes.md"), 2), (str(sandbox / "src/a.py"), 1)]
    assert sorted(search(pattern="TODO", output_mode="files_only")["files"]) == [
        str(sandbox / "notes.md"), str(sandbox / "src/a.py")]
    assert search(pattern="TODO", file_glob="*.py")["matches"] == [
        {"path": str(sandbox / "src/a.py"), "line": 2, "content": "TODO: one"}]
    assert sorted(search(pattern="*.py", target="files")["files"]) == [str(sandbox / "src/a.py")]
    context = search(pattern="TODO: one", context=1)["matches"]
    assert [(m["line"], m["content"]) for m in context] == [(1, "x = 1"), (2, "TODO: one"), (3, "y = 2")]
    protected = search(pattern="secret", path="~/.hermes")
    assert "secret" not in json.dumps(protected) and protected["_omitted"] == "1 protected result(s) omitted."
    assert "secret" not in json.dumps(search(pattern="secret"))
    assert (shutil.which("rg", path=tools) is None) is shell


def test_a_python3_older_than_3_9_is_passed_over_for_shell_commands(tmp_path: Path) -> None:
    """A host whose `python3` is older than the peer needs (RHEL 8's 3.6) answers through shell commands, as a host
    with no Python does, instead of failing every file call."""
    ctx = _context(tmp_path)
    tools = Path(_shell_only(tmp_path))
    old = tools / "python3"   # the real interpreter, made to report 3.6 before it runs the launcher's code
    old.write_text(f"#!/bin/sh\nexec {sys.executable} -I -S -c 'import sys; sys.version_info = (3, 6, 8); "
                   "exec(compile(sys.argv[1], \"peer\", \"exec\"))' \"$4\" \"$5\"\n")
    old.chmod(0o755)
    _mount(ctx, tmp_path / "sandbox", path=str(tools))
    (tmp_path / "sandbox" / "a.txt").write_bytes(b"alpha\n")
    assert json.loads(read_file({"path": "a.txt"}, ctx))["content"] == "1|alpha"
    assert ctx.state.extra["exec.environment"].python_peer is False


def test_a_named_users_home_is_expanded_where_python_reads_the_files(tmp_path: Path) -> None:
    """`~name/...` is that user's home there, as `Path.expanduser` reads it (the Python peer's expansion before the
    guard was rebuilt from facts)."""
    ctx = _context(tmp_path)
    answer = json.loads(read_file({"path": "~root/hermes-no-such-file"}, ctx))
    assert "/root/hermes-no-such-file" in json.dumps(answer) and "~root" not in json.dumps(answer), answer


def test_remote_denials_and_validation_never_land_an_earlier_change(tmp_path: Path) -> None:
    ctx = _context(tmp_path)
    sandbox = tmp_path / "sandbox"
    protected = sandbox / ".hermes/profiles/friend/auth.json"
    protected.parent.mkdir(parents=True)
    protected.write_bytes(b"private text")
    (sandbox / "public.txt").symlink_to(protected)
    assert "denied" in json.loads(read_file({"path": "public.txt"}, ctx))["error"]
    assert "private text" not in search_files({"pattern": "private", "path": "public.txt"}, ctx)
    for invalid in ["*** Add File: bad.json\n+{", "*** Delete File: public.txt", "*** Update File: absent\n-old\n+new",
                    "*** Add File: ~/.ssh/authorized_keys\n+denied", "*** Move File: early -> ../outside"]:
        result = json.loads(patch({"patch": "*** Add File: early\n+ok\n" + invalid}, ctx))
        assert result.get("error") and not (sandbox / "early").exists()
    assert protected.read_bytes() == b"private text" and not list(ctx.cwd.iterdir())


def test_read_ledger_tracks_backend_identity_replacement_and_external_edits(tmp_path: Path) -> None:
    ctx = _context(tmp_path)
    remote = tmp_path / "sandbox/current"
    remote.write_bytes(b"first")
    assert json.loads(read_file({"path": "current"}, ctx))["content"] == "1|first"
    assert json.loads(read_file({"path": "current"}, ctx))["status"] == "unchanged"
    remote.write_bytes(b"other")
    assert json.loads(write_file({"path": "current", "content": "no"}, ctx))["stale_write_blocked"]
    assert json.loads(read_file({"path": "current"}, ctx))["content"] == "1|other"
    _mount(ctx, remote.parent)
    assert json.loads(write_file({"path": "current", "content": "no"}, ctx))["stale_write_blocked"]
    assert json.loads(read_file({"path": "current"}, ctx))["content"] == "1|other"
    assert json.loads(write_file({"path": "current", "content": "ok"}, ctx))["verified"]
    assert remote.read_bytes() == b"ok" and not list(ctx.cwd.iterdir())


def test_missing_or_misconfigured_backend_never_falls_back_to_host(tmp_path: Path) -> None:
    ctx = _context(tmp_path)
    (ctx.cwd / "secret").write_text("local only")
    _mount(ctx, tmp_path / "sandbox", python=False)
    bad = replace(ctx, environ={"TERMINAL_ENV": "invalid"})
    for target in (ctx, bad):
        for handler, args in [(read_file, {"path": "secret"}), (write_file, {"path": "new", "content": "private"}),
                              (patch, {"path": "secret", "old_string": "local", "new_string": "modified"}),
                              (search_files, {"pattern": "local"})]:
            assert "error" in json.loads(handler(args, target))
    assert list(ctx.cwd.iterdir()) == [ctx.cwd / "secret"] and (ctx.cwd / "secret").read_text() == "local only"


def test_docker_host_path_mapping_is_lexical_and_honors_current_directory(tmp_path: Path) -> None:
    ctx = _context(tmp_path)
    ctx = replace(ctx, environ={"TERMINAL_ENV": "docker", "TERMINAL_DOCKER_MOUNT_CWD_TO_WORKSPACE": "true"})
    sandbox = tmp_path / "sandbox"
    (sandbox / "nested").mkdir()
    _mount(ctx, sandbox)
    env = ctx.state.extra["exec.environment"]
    ctx.state.workdir = Workdir(str(sandbox / "nested"), host=False)   # where the sandbox's last command ended
    assert json.loads(write_file({"path": "a", "content": "nested"}, ctx))["verified"]
    assert (sandbox / "nested/a").read_bytes() == b"nested"
    from hermes.tools.files.remote import Peer

    peer = Peer(env, ctx)
    assert peer._name(str(ctx.cwd / "a")) == "/workspace/a"
    assert peer._name(str(tmp_path / "external")) == str(tmp_path / "external")


@pytest.mark.parametrize("python", [True, False])
def test_reference_picker_uses_only_the_connected_terminals_filesystem(tmp_path: Path, python: bool) -> None:
    """The picker's completion and preview read the terminal's files, through the Python peer or, where there is no
    Python, through shell commands, with the same answers."""
    from hermes.tools.files.routing import complete_remote, preview_remote

    ctx = _context(tmp_path)
    sandbox = tmp_path / "sandbox"
    if not python:
        _mount(ctx, sandbox, path=_shell_only(tmp_path))
    (sandbox / "remote notes.md").write_bytes(b"guest\x00data")
    (sandbox / "remote docs").mkdir()
    (sandbox / "remote docs/summary.md").touch()
    (ctx.cwd / "remote host.md").touch()
    selected = policy(ctx.config, ctx.environ)
    assert complete_remote(ctx, selected, "re", "file", 1) == ("remote notes.md",)
    assert complete_remote(ctx, selected, "~/re", "folder", 1) == ("~/remote docs/",)
    assert complete_remote(ctx, selected, "remote docs/s", "file", 1) == ("remote docs/summary.md",)
    assert complete_remote(ctx, selected, "../host/", "any", 1) == ()
    assert complete_remote(ctx, selected, "re", "any", 10) == ("remote docs/", "remote notes.md")
    (ctx.cwd / "remote notes.md").write_text("host file")
    assert preview_remote(ctx, selected, "remote notes.md", 24) == b"guest\x00data"
    (sandbox / "alias.md").symlink_to(ctx.cwd / "remote notes.md")
    (sandbox / "hard.md").hardlink_to(ctx.cwd / "remote notes.md")
    for name in ("alias.md", "hard.md", "../host/remote notes.md", "remote host.md"):
        with pytest.raises((ValueError, PermissionError)):
            preview_remote(ctx, selected, name, 24)
    with pytest.raises(PermissionError):
        preview_remote(replace(ctx, state=ConversationState()), selected, "remote notes.md", 24)
    assert ctx.state.extra["exec.environment"].python_peer is python
    _mount(ctx, sandbox, python=False)
    assert complete_remote(ctx, selected, "re", "any", 10) == ()
    assert complete_remote(replace(ctx, state=ConversationState()), selected, "re", "any", 10) == ()


@pytest.mark.parametrize("swap", ["parent", "stage"])
@pytest.mark.parametrize("existing", [False, True])
def test_worker_rejects_a_replaced_folder_or_staging_entry(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, swap: str, existing: bool) -> None:
    from hermes.tools.files import remote, worker
    from hermes.tools.files.instruction_match import instruction

    ctx = _context(tmp_path)
    guest = tmp_path / "sandbox"
    monkeypatch.setenv("HOME", str(guest))
    project = guest / "project"
    project.mkdir()
    target = project / "doc"
    if existing:
        target.write_bytes(b"old")
    expected = {"sha": hashlib.sha256(b"old").hexdigest()} if existing else {"absent": True}
    request = {"resolved": str(target), "expected": expected, "data": base64.b64encode(b"mine").decode()}
    peer = remote.Peer(ctx.state.extra["exec.environment"], ctx)
    guard = worker.Guard.here(peer._guard(), guest / ".hermes", instruction)
    sync = os.fsync
    swapped: list[Path] = []

    def change(fd: int) -> None:
        sync(fd)
        if swapped:
            return
        for staged in project.iterdir():
            if staged != target and os.path.samestat(staged.stat(), os.fstat(fd)):
                if swap == "parent":
                    project.rename(guest / "retired")
                    project.mkdir()
                    if existing:
                        target.write_bytes(b"old")
                else:
                    staged.rename(guest / "moved")
                staged.write_bytes(b"someone else")
                staged.chmod(0o600)
                swapped.append(staged)
                break

    monkeypatch.setattr(os, "fsync", change)
    with pytest.raises((OSError, ValueError)):
        worker._apply(target, request, guard)
    assert swapped and swapped[0].read_bytes() == b"someone else"
    assert swapped[0].stat().st_mode & 0o777 == 0o600
    assert not (ctx.cwd / "doc").exists()
    if existing:
        assert target.read_bytes() == b"old"
    else:
        assert not target.exists()
    if swap == "parent":
        assert {p.name for p in (guest / "retired").iterdir()} == ({"doc"} if existing else set())
