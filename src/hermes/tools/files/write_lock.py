"""Overlapping edits, including changes across multiple files, share these locks."""

import os
import threading
from collections.abc import Generator
from contextlib import ExitStack, contextmanager

# Only overlapping edits need to wait. Fixed stripes keep the lock table bounded for long-lived
# gateways and avoid leaving files in a user's project. All multi-file calls lock in the same order.
_EDIT_LOCKS = tuple(threading.RLock() for _ in range(128))


@contextmanager
def editing(*paths: str) -> Generator[None]:
    """Hold every affected canonical path together for the full check and write in this process.

    Include both names for a rename. Locks cover exact paths, not their descendants.
    """
    with ExitStack() as held:
        for i in sorted({hash(os.path.normcase(path)) % len(_EDIT_LOCKS) for path in paths}):
            held.enter_context(_EDIT_LOCKS[i])
        yield
