"""A save must not clobber an external edit that arrived while its bytes were being staged."""

import json
import os
from pathlib import Path

import pytest
from tests.integration.test_core_tools_handlers import _ctx

from hermes.tools.files.patch import patch
from hermes.tools.files.read import read_file
from hermes.tools.files.write import write_file


@pytest.mark.parametrize("action", ["create", "overwrite", "patch", "batch"])
def test_other_writers_keep_their_bytes_during_staging(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, action: str) -> None:
    ctx = _ctx(tmp_path)
    target = ctx.cwd / "notes.txt"
    if action != "create":
        target.write_bytes(b"old\n")
        read_file({"path": target.name}, ctx)
    sync = os.fsync
    changed = False

    def concurrent_edit(fd: int) -> None:
        nonlocal changed
        sync(fd)
        if changed:
            return
        # Another editor saves after validation, before the atomic commit.
        if any(p != target and os.path.samestat(p.stat(), os.fstat(fd)) for p in ctx.cwd.iterdir()):
            target.write_bytes(b"new\n")
            changed = True

    monkeypatch.setattr(os, "fsync", concurrent_edit)
    if action == "batch":
        reply = patch({"patch": "*** Begin Patch\n*** Update File: notes.txt\n@@\n-old\n+mine\n*** End Patch"}, ctx)
    elif action == "patch":
        reply = patch({"path": target.name, "old_string": "old", "new_string": "mine"}, ctx)
    else:
        reply = write_file({"path": target.name, "content": "mine\n"}, ctx)
    assert changed
    assert target.read_bytes() == b"new\n"
    rejected = json.loads(reply)
    assert rejected.get("error") and not rejected.get("files_modified")
    assert list(ctx.cwd.iterdir()) == [target]
    read_file({"path": target.name}, ctx)
    assert json.loads(write_file({"path": target.name, "content": "merged\n"}, ctx))["verified"]
    assert target.read_bytes() == b"merged\n"


@pytest.mark.skipif(os.name == "nt", reason="renames a directory containing an open file")
@pytest.mark.parametrize("existing", [False, True])
def test_cleanup_stays_with_the_directory_where_bytes_were_staged(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, existing: bool) -> None:
    ctx = _ctx(tmp_path)
    target = ctx.cwd / "important.txt"
    retired = tmp_path / "retired"
    if existing:
        target.write_bytes(b"old")
        read_file({"path": target.name}, ctx)
    sync = os.fsync
    replacement: list[Path] = []

    def exchange(fd: int) -> None:
        sync(fd)
        if replacement:
            return
        for path in ctx.cwd.iterdir():
            if path != target and os.path.samestat(path.stat(), os.fstat(fd)):
                ctx.cwd.rename(retired)
                ctx.cwd.mkdir()
                path.write_bytes(b"another editor")
                replacement.append(path)
                break

    monkeypatch.setattr(os, "fsync", exchange)
    result = json.loads(write_file({"path": target.name, "content": "mine"}, ctx))
    assert "error" in result
    assert not target.exists()
    assert replacement and replacement[0].read_bytes() == b"another editor"
    assert list(retired.iterdir()) == ([retired / target.name] if existing else [])
    if existing:
        assert (retired / target.name).read_bytes() == b"old"


@pytest.mark.skipif(os.name == "nt", reason="POSIX modes and symbolic links")
def test_approved_edits_keep_symlink_and_existing_file_permissions(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path)
    target, link = ctx.cwd / "text.md", ctx.cwd / "link.md"
    target.write_bytes(b"\xef\xbb\xbfline\r\n")
    target.chmod(0o640)
    link.symlink_to(target.name)
    read_file({"path": link.name}, ctx)
    assert json.loads(write_file({"path": link.name, "content": "updated\n"}, ctx))["verified"]
    assert link.is_symlink() and target.stat().st_mode & 0o777 == 0o640
    assert target.read_bytes() == b"\xef\xbb\xbfupdated\r\n"


@pytest.mark.skipif(os.name == "nt", reason="POSIX exclusive publication uses a hard link")
def test_unsupported_exclusive_create_leaves_no_file_and_no_temporary_bytes(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _ctx(tmp_path)

    def unsupported(*args, **kwargs) -> None:
        raise OSError("links unavailable on this filesystem")

    monkeypatch.setattr(os, "link", unsupported)
    result = json.loads(write_file({"path": "new.txt", "content": "draft"}, ctx))
    assert "links unavailable" in result["error"]
    assert not list(ctx.cwd.iterdir())


def test_windows_sharing_retry_checks_again_before_replacing(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from hermes.core import fs

    target = tmp_path / "held"
    target.write_bytes(b"original")
    calls: list[str] = []

    def check() -> None:
        calls.append("check")
        if target.read_bytes() != b"original":
            raise OSError("the editor saved")

    class SharingViolation(PermissionError):
        winerror = 32

    def held(source: str, dest: str) -> None:
        calls.append("rename")
        raise SharingViolation("in use")

    def edit(_delay: float) -> None:
        target.write_bytes(b"changed")

    with monkeypatch.context() as patcher:
        patcher.setattr(fs, "_NT", True)
        patcher.setattr(fs.time, "sleep", edit)
        patcher.setattr(os, "replace", held)
        with pytest.raises(OSError, match="the editor saved"):
            fs.atomic_write(target, b"mine", before_replace=check)
    assert calls == ["check", "rename", "check"]
    assert list(tmp_path.iterdir()) == [target]
    assert target.read_bytes() == b"changed"


@pytest.mark.skipif(os.name == "nt", reason="renames an open staged file")
def test_a_replaced_staging_file_is_never_published_or_removed(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _ctx(tmp_path)
    target = ctx.cwd / "document"
    target.write_bytes(b"original")
    read_file({"path": target.name}, ctx)
    sync = os.fsync
    replacements: list[Path] = []

    def substitute(fd: int) -> None:
        sync(fd)
        if replacements:
            return
        for path in ctx.cwd.iterdir():
            if path != target and os.path.samestat(path.stat(), os.fstat(fd)):
                path.rename(tmp_path / "moved")
                path.write_bytes(b"different file")
                replacements.append(path)
                return

    monkeypatch.setattr(os, "fsync", substitute)
    result = json.loads(write_file({"path": target.name, "content": "mine"}, ctx))
    assert "error" in result
    assert target.read_bytes() == b"original"
    assert replacements and replacements[0].read_bytes() == b"different file"
