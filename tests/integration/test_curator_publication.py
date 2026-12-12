"""An outside editor can claim a file name without participating in skill locks."""

import os
from pathlib import Path

import pytest

from hermes.core import fs
from hermes.tools.knowledge.skills import curator_restore


def test_late_destination_is_not_replaced(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    staged, chosen = tmp_path / "incoming", tmp_path / "chosen"
    staged.write_text("staged")
    exists = os.path.lexists

    def arrive(path: str | os.PathLike[str]) -> bool:
        result = exists(path)
        if path == chosen and not result:
            chosen.write_text("outside editor")
        return result

    monkeypatch.setattr(os.path, "lexists", arrive)
    with pytest.raises(FileExistsError):
        curator_restore._move(staged, chosen)
    assert chosen.read_text() == "outside editor"
    assert staged.read_text() == "staged"


def test_cross_folder_rename_cannot_replace_an_empty_directory(tmp_path: Path) -> None:
    source, destination = tmp_path / "staging", tmp_path / "other" / "snapshot"
    source.mkdir()
    destination.mkdir(parents=True)
    first, second = source.stat(), destination.stat()
    with pytest.raises(FileExistsError):
        fs.rename_exclusive(source, destination)
    assert os.path.samestat(first, source.stat()) and os.path.samestat(second, destination.stat())


def test_unsupported_exclusive_move_never_falls_back_to_ordinary_posix_rename(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    source, target = tmp_path / "a", tmp_path / "b"
    source.write_text("outgoing")
    monkeypatch.setattr(fs, "supports_exclusive_rename", lambda: False)
    with pytest.raises(OSError, match="exclusive rename"):
        fs.rename_exclusive(source, target)
    assert source.read_text() == "outgoing" and not target.exists()
