"""A runtime store a test owns, holding one package found in this machine's shared store.

Tests that launch a real Chromium or cua-driver used to point `HERMES_RUNTIME_DIR` at the shared store and rely
on `main`'s `facts.json` in it, which any other Hermes process using that store converts and removes (pm's
take-over), so they failed whenever another run had touched it. Each test now gets its own store: the package's
folder linked file by file (hard links: no copy on the same filesystem) and a `facts.json` naming it.
"""

import json
import os
import shutil
from pathlib import Path


def own_store(tmp: Path, package: str, folder: Path) -> Path:
    """`<tmp>/store` with *folder* (a directory of the shared store) recorded as *package*."""
    store = tmp / "store"
    target = store / folder.name
    if not target.exists():
        link_tree(folder, target)
    facts = store / "facts.json"
    known = json.loads(facts.read_text()) if facts.exists() else {"packages": {}}
    known["packages"][package] = {"entry": folder.name}
    facts.write_text(json.dumps(known))
    return store


def link_tree(folder: Path, target: Path) -> None:
    """*folder* at *target*, file by file as hard links (a copy where the filesystem refuses one)."""
    shutil.copytree(folder, target, symlinks=True, copy_function=_link)


def _link(source: str, destination: str) -> None:
    try:
        os.link(source, destination)
    except OSError:
        shutil.copy2(source, destination)
