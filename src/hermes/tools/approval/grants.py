""""Always" answers, written to `command_allowlist` in the profile's config.yaml.

One locked read-patch-write of that one key (`ConfigStore.update`): entries the user added or
removed by hand since this process read the file stay as they are, and only the new keys are
added. Main writes the list sorted; so does this, so a user's file reads the same."""
from __future__ import annotations

import logging
from collections.abc import Iterable
from typing import TYPE_CHECKING

from hermes.core.config.store import ConfigStore
from hermes.tools.approval.policy import read_allowlist

if TYPE_CHECKING:
    from pathlib import Path

    from hermes.core.config.yaml import Document

logger = logging.getLogger(__name__)


def remember_always(root: Path, keys: Iterable[str]) -> None:
    """Add *keys* to `command_allowlist` of the profile at *root*. A failed write (an unreadable
    config.yaml) is logged and leaves the file as it is: the call it answered still runs."""
    added = set(keys)

    def patch(doc: Document) -> None:
        current = read_allowlist(doc.get(("command_allowlist",)))
        if not added <= current:
            doc.set(("command_allowlist",), sorted(current | added))

    try:
        ConfigStore(root).update(patch)
    except Exception as error:  # the approval stands for this call even when it cannot be saved
        logger.warning("could not save command_allowlist: %s", error)
