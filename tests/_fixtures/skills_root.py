"""Point the current test's profile skills dir (``$HERMES_HOME/skills``) at a directory the test fills.

The product reads skills from ``get_skills_dir()`` only; a test that builds its skill tree elsewhere links
the per-test home's ``skills`` entry to that tree, so every surface resolves it the way it resolves a
real profile.
"""

from __future__ import annotations

import os
import sys
from contextlib import nullcontext
from pathlib import Path

from hermes_constants import get_skills_dir


def skills_root_at(path: os.PathLike[str] | str) -> nullcontext:
    """Make ``$HERMES_HOME/skills`` a link to *path* (created when missing) for the rest of the test.
    Returns a no-op context so it also reads as a ``with`` scope."""
    target = Path(path)
    target.mkdir(parents=True, exist_ok=True)
    link = get_skills_dir()
    if os.path.normcase(os.path.abspath(link)) == os.path.normcase(os.path.abspath(target)):
        return nullcontext()
    if link.is_symlink() or (sys.platform == "win32" and link.is_junction()):
        link.unlink()
    elif link.is_dir():
        if any(link.iterdir()):  # something already wrote there; linking now would hide it
            raise AssertionError(f"{link} already has content: call skills_root_at() before writing to it")
        link.rmdir()
    link.parent.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":  # a junction needs no symlink privilege
        import _winapi
        _winapi.CreateJunction(str(target.resolve()), str(link))
    else:
        link.symlink_to(target.resolve(), target_is_directory=True)
    return nullcontext()
