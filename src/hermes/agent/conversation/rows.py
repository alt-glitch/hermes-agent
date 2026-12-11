"""The store's boundary: a stored user row becomes a `UserMessage`, once, when a conversation is read.

A row this build wrote carries its parts (`codec`); any other row (`main`'s, an earlier build's, a
row `main` edited since, parts of another version) is read from its text by `legacy`, the one
place the text forms are known.
"""

import logging

from hermes.agent.conversation import codec, legacy, wire
from hermes.agent.conversation.parts import UserMessage
from hermes.store import MessageRecord

logger = logging.getLogger(__name__)


def decode(record: MessageRecord) -> UserMessage:
    """*record* (a user row) as typed parts."""
    content = record.content or ""
    if record.display_metadata is not None:
        try:
            kept = codec.decode(record.display_metadata, record.content, record.api_content)
            # The parts must give back the row's own text: a serializer changed since cannot alter
            # what a resumed request repeats.
            if kept is not None and (row := wire.stored(kept)).content == content \
                    and row.api_content == record.api_content:
                return kept
        except codec.Undecodable as error:
            logger.info("a stored row's parts cannot be read (%s); reading its text", error)
    return legacy.decode(content, record.api_content)
