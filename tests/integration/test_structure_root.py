"""The two tree-root files every installed copy of `main` calls during `hermes update` stay where they are.

`main`'s updater runs `<checkout>/hermes_cli/update_completion.py` by path, and `main`'s launcher imports
`hermes_bootstrap` from the checkout root (`notes/plans/services.md`). Moving either strands every install
still on `main`, so each says so in its first docstring line and this test fails if one moves or loses it.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("rel", ["hermes_bootstrap.py", "hermes_cli/update_completion.py"])
def test_contract_file_is_at_the_root_and_says_why(rel: str) -> None:
    path = ROOT / rel
    assert path.is_file(), f"{rel} is a contract with every `main` install: it must stay at the tree root"
    doc = ast.get_docstring(ast.parse(path.read_text(encoding="utf-8"))) or ""
    assert "`main`" in doc.splitlines()[0], f"{rel}: the first docstring line must say which of main's paths calls it"
    assert "contract" in doc, f"{rel}: the docstring must say the path is a contract"
