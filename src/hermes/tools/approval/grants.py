""""Always" answers, written to `command_allowlist` in the profile's config.yaml.

One locked read-patch-write of that one key (`ConfigStore.update`): entries the user added or
removed by hand since this process read the file stay as they are, and only the new keys are
added. Main writes the list sorted; so does this, so a user's file reads the same."""

import logging
from collections.abc import Iterable
from typing import TYPE_CHECKING

from hermes.core.config.store import ConfigStore
from hermes.tools.approval.policy import parse_allowlist, read_allowlist

if TYPE_CHECKING:
    from pathlib import Path

    from hermes.core.config.yaml import Document

logger = logging.getLogger(__name__)


def merge(root: Path, keys: Iterable[str]) -> frozenset[str]:
    """Add grants to the latest file and return exactly the set published by this write."""
    added = set(keys)

    def patch(doc: Document) -> None:
        current = parse_allowlist(doc.data.get("command_allowlist"))
        if current is None:
            raise ValueError("command_allowlist must be a list of strings")
        if not added <= current:
            doc.set(("command_allowlist",), sorted(current | added))

    saved = ConfigStore(root).update(patch)
    return read_allowlist(saved.get(("command_allowlist",)))


def remember_always(root: Path, keys: Iterable[str]) -> None:
    """A failed write is logged and leaves the file as it is. The approved call still runs."""
    try:
        merge(root, keys)
    except Exception as error:  # the approval stands for this call even when it cannot be saved
        logger.warning("could not save command_allowlist: %s", error)
