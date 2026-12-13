"""Context references (`@file:...`, `@diff`) in text a platform added to a message, made inert.

The agent expands an `@kind:` reference in what the user wrote. Text the sender did not write (a venue's name, a
link preview, a contact card) must not expand: its `@` becomes the fullwidth at sign (U+FF20), so the agent still
reads the words and nothing is fetched (`main`'s `agent/context_references.inert_references`).
"""

import re
from typing import Final

REFERENCE: Final = re.compile(r"(?<![\w/])@(?:(?:diff|staged)(?![\w-])|[A-Za-z][\w-]*:(?=\S|$)|(?:diff|staged)\b)")
FULLWIDTH_AT: Final = chr(0xFF20)


def inert(text: str) -> str:
    return REFERENCE.sub(lambda match: FULLWIDTH_AT + match.group()[1:], text)
