"""Skill discovery and activation read files, including linked ones, without waiting on streams."""

import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from hermes.slash.skills import bundles
from hermes.tools.knowledge.skills import view, writes
from hermes.tools.knowledge.skills.manifest import Manifest, ManifestError, read_manifest

_GUIDE = "---\r\nname: guide\r\ndescription: Example\r\n---\r\n\r\nWelcome.\r\n"


@pytest.mark.platforms("posix")
@pytest.mark.parametrize("source", ["manifest", "view", "revision", "bundle"])
def test_a_pipe_cannot_hold_discovery_or_a_waiting_skill_open(tmp_path: Path, source: str) -> None:
    path = tmp_path / ("skill-bundles/piped.yaml" if source == "bundle" else "skills/guide/SKILL.md")
    path.parent.mkdir(parents=True)
    os.mkfifo(path)

    def check() -> None:
        match source:
            case "bundle":
                assert not bundles(tmp_path, {})
            case "manifest":
                assert isinstance(read_manifest(path), ManifestError)
            case "view":
                with pytest.raises(OSError):
                    view.read_text(path)
            case "revision":
                with pytest.raises(OSError):
                    writes.document(path)

    with ThreadPoolExecutor(max_workers=1) as pool:
        # A real FIFO with a writer but no data. Release a broken blocking reader even on timeout.
        writer = os.open(path, os.O_RDWR | os.O_NONBLOCK)
        try:
            pool.submit(check).result(timeout=2)
        finally:
            os.close(writer)


@pytest.mark.platforms("posix")
def test_linked_sources_preserve_text_and_bind_the_actual_file(tmp_path: Path) -> None:
    a, b = tmp_path / "first", tmp_path / "second"
    for target in (a, b):
        target.write_bytes(_GUIDE.encode("utf-8-sig"))
    link = tmp_path / "SKILL.md"
    link.symlink_to(a)
    assert isinstance(read_manifest(link), Manifest)
    assert view.read_text(link) == _GUIDE.replace("\r\n", "\n")
    text, first = writes.document(link)
    assert text == _GUIDE
    link.unlink()
    link.symlink_to(b)
    assert writes.document(link)[1] != first
    assert link.is_symlink() and a.read_bytes() == b.read_bytes()


@pytest.mark.platforms("posix")
def test_a_link_retargeted_during_the_read_cannot_issue_a_revision_for_another_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    first, second = tmp_path / "first", tmp_path / "second"
    first.write_text("original")
    second.write_text("next")
    link = tmp_path / "SKILL.md"
    link.symlink_to(first)
    read = writes.read_regular_bytes

    def switching(path: Path) -> bytes:
        data = read(path)
        link.unlink()
        link.symlink_to(second)
        return data

    monkeypatch.setattr(writes, "read_regular_bytes", switching)
    with pytest.raises(OSError, match="changed"):
        writes.document(link)
    assert link.read_text() == "next"
