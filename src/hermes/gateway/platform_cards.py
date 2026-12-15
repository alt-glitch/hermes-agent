"""What the Messaging page says about each platform, as main's page says it: the order, the name, a
one-line description, the setup guide, and each setting's prompt, help, help link and flags
(`platform_cards.json`, generated from main's recorded answer by
scripts/contracts/desktop/main/platform_cards.py).
"""

import json
from dataclasses import dataclass
from functools import cache
from importlib.resources import files

from hermes import gateway


@dataclass(frozen=True, slots=True)
class FieldCard:
    key: str
    prompt: str
    description: str
    url: str
    required: bool
    advanced: bool


@dataclass(frozen=True, slots=True)
class PlatformCard:
    id: str
    name: str
    description: str
    docs_url: str
    fields: tuple[FieldCard, ...]


@cache
def cards() -> dict[str, PlatformCard]:
    """Every card by platform id, in main's order."""
    data = json.loads(files(gateway).joinpath("platform_cards.json").read_text(encoding="utf-8"))
    return {row["id"]: PlatformCard(row["id"], row["name"], row["description"], row["docs_url"],
                                    tuple(FieldCard(**field) for field in row["fields"]))
            for row in data["platforms"]}
