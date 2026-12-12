"""One log snapshot, even when the file or logs directory moves between selection and open."""

import builtins
from collections.abc import Callable
from pathlib import Path

import pytest

from hermes.core import log_tail
from hermes.core.log_tail import SMALL, Filters, tail


@pytest.mark.parametrize("size", [16, SMALL + 100])
@pytest.mark.parametrize("replace", ["log", "link", "directory"])
def test_log_tail_refuses_a_changed_file_before_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                     size: int, replace: str) -> None:
    folder = tmp_path / "logs"
    folder.mkdir()
    path = folder / "agent.log"
    path.write_bytes(b"a" * size + b"\nvisible\n")
    other = tmp_path / "unrelated"
    other.mkdir()
    changed = other / path.name
    changed.write_text("unrelated\n")

    def rotate(name: Path, mode: str = "r", *, opener: Callable[[str, int], int] | None = None,
               encoding: str | None = None, errors: str | None = None) -> object:
        if replace == "directory":
            folder.rename(tmp_path / "retired")
            folder.symlink_to(other, target_is_directory=True)
        else:
            path.rename(folder / "retired")
            if replace == "link":
                path.symlink_to(changed)
            else:
                changed.rename(path)
        return builtins.open(name, mode, opener=opener, encoding=encoding, errors=errors)

    monkeypatch.setattr(log_tail, "open", rotate, raising=False)
    with pytest.raises(OSError):
        tail(path, 1, Filters())
    assert (tmp_path / "retired").exists() or (folder / "retired").exists()


def test_log_tail_rejects_non_regular_or_redirected_sources(tmp_path: Path) -> None:
    path = tmp_path / "agent.log"
    target = tmp_path / "other.log"
    target.write_text("outside\n")
    path.symlink_to(target)
    with pytest.raises(OSError):
        tail(path, 2, Filters())
    path.unlink()
    path.mkdir()
    with pytest.raises(OSError):
        tail(path, 2, Filters())


@pytest.mark.parametrize("size", [8, SMALL + 100])
def test_log_snapshot_handles_utf8_and_coherent_append(tmp_path: Path, size: int) -> None:
    path = tmp_path / "agent.log"
    path.write_bytes(b"\xef\xbb\xbf" + b"a" * size + b"\n" + "Café\n".encode())
    assert tail(path, 1, Filters()) == ["Café\n"]


@pytest.mark.parametrize("size", [16, SMALL + 100])
def test_follow_reads_appends_on_the_selected_descriptor(tmp_path: Path, size: int) -> None:
    path = tmp_path / "agent.log"
    path.write_bytes(b"a" * size + b"\nstart\n")
    with log_tail.open_log(path) as handle:
        assert log_tail.read_tail(handle, 1, Filters()) == ["start\n"]
        with path.open("ab") as output:
            output.write(b"just appended\n")
        assert handle.readline() == b"just appended\n"
