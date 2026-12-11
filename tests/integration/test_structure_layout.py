"""The tree has the layout `scripts/structure/layout.toml` gives it, and the codemod that applies it converges.

The codemod is what other leads run on their branches, so it is tested here on small git trees made for it:
a row moves a module and rewrites its importers, its string references and its siblings' imports; a module
the table does not name is moved by rule; a second run changes nothing.
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


apply = _load("structure_apply", ROOT / "scripts/structure/apply.py")


def test_the_tree_is_converted_and_holds_no_private_module() -> None:
    report = apply.run(ROOT, {}, True)
    assert report.moved == [], "modules the layout table moves are back: run scripts/structure/apply.py"
    under = sorted(
        str(p.relative_to(ROOT))
        for base in ("src/hermes", "src/pm")
        for p in (ROOT / base).rglob("_*.py")
        if not p.name.startswith("__")
    )
    assert under == [], "no `_name.py` module in hermes or pm: name it for what it holds (notes/plans/structure.md)"


def _git_tree(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    for command in (["init", "-q"], ["add", "."]):
        subprocess.run(["git", "-C", str(root), *command], check=True, capture_output=True)
    return root


TABLE = """
[moves]
"src/hermes/a/_wire.py" = "src/hermes/a/transport/wire.py"

[packages]
"src/hermes/a/transport" = "How the bytes travel."

[public]
"hermes.a" = ["transport"]
"""

FILES = {
    "src/hermes/__init__.py": '"""Hermes."""\n',
    "src/hermes/a/__init__.py": '"""A."""\n\n__all__ = ["run"]\n\n\ndef run() -> None: ...\n',
    "src/hermes/a/_wire.py": (
        '"""Wire."""\n\nfrom hermes.a import _codec\n\n\ndef send() -> bytes:\n    return _codec.encode()\n'
    ),
    "src/hermes/a/_codec.py": '"""Codec."""\n\n\ndef encode() -> bytes:\n    return b""\n',
    "src/hermes/b/__init__.py": '"""B."""\n',
    "src/hermes/b/user.py": (
        '"""Uses `hermes.a._wire`."""\n\nfrom hermes.a import _wire\n\nHANDLER = "hermes.a._wire:send"\n\n\n'
        "def go() -> bytes:\n    return _wire.send()\n"
    ),
}


def test_a_row_moves_the_module_and_rewrites_every_reference(tmp_path: Path) -> None:
    root = _git_tree(tmp_path / "tree", FILES)
    table = tmp_path / "layout.toml"
    table.write_text(TABLE, encoding="utf-8")
    report = apply.run(root, {}, False, table)
    assert report.conflicts == []
    assert ("src/hermes/a/_wire.py", "src/hermes/a/transport/wire.py") in report.moved
    assert ("src/hermes/a/_codec.py", "src/hermes/a/codec.py") in report.by_rule
    user = (root / "src/hermes/b/user.py").read_text(encoding="utf-8")
    assert "from hermes.a.transport import wire" in user
    assert '"hermes.a.transport.wire:send"' in user and "return wire.send()" in user
    assert "`hermes.a.transport.wire`" in user
    wire = (root / "src/hermes/a/transport/wire.py").read_text(encoding="utf-8")
    assert "from hermes.a import codec" in wire and "codec.encode()" in wire
    assert (root / "src/hermes/a/transport/__init__.py").read_text(encoding="utf-8") == '"""How the bytes travel."""\n'
    assert '"transport"' in (root / "src/hermes/a/__init__.py").read_text(encoding="utf-8")

    again = apply.run(root, {}, False, table)
    assert not again.changed(), "a second run must change nothing"


def test_a_package_attribute_the_new_module_would_shadow_needs_a_person(tmp_path: Path) -> None:
    files = {
        **FILES,
        "src/hermes/a/__init__.py": '"""A."""\n\n__all__ = ["transport"]\n\n\ndef transport() -> None: ...\n',
    }
    root = _git_tree(tmp_path / "tree", files)
    table = tmp_path / "layout.toml"
    table.write_text(TABLE, encoding="utf-8")
    report = apply.run(root, {}, False, table)
    assert any("also binds `transport`" in line for line in report.conflicts)
